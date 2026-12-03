"""Gọi GraphQL API của Facebook qua JS trong trang đang mở.

``GraphQLMixin`` chứa phần transport dùng chung: lấy token live (fb_dtsg,
lsd, user id), dựng payload, gọi ``/api/graphql/`` và xử lý response
NDJSON. Phần phân trang/parse dữ liệu thuộc về từng nhóm chức năng.
"""

from __future__ import annotations

import base64
import json
import re
import time
import uuid
from urllib.parse import parse_qs, quote, urlsplit

from selenium.common.exceptions import WebDriverException

from services.comment_extractor import (
    feedback_global_id,
    reply_feedback_global_id,
)
from services.reaction_extractor import normalize_reaction_type


# Relay provider values observed in both personal and group composer captures.
SHARE_RELAY_VARIABLES = {
    "__relay_internal__pv__GeminiUFISaveToKnowledgeHubGKrelayprovider": False,
    "__relay_internal__pv__CometUFIShareActionMigrationrelayprovider": True,
    "__relay_internal__pv__GHLShouldChangeSponsoredDataFieldNamerelayprovider": True,
    "__relay_internal__pv__GHLShouldChangeAdIdFieldNamerelayprovider": True,
    "__relay_internal__pv__CometUFI_dedicated_comment_routable_dialog_gkrelayprovider": True,
    "__relay_internal__pv__CometUFICommentAutoTranslationTyperelayprovider": "AUTO_TRANSLATE",
    "__relay_internal__pv__IsWorkUserrelayprovider": False,
    "__relay_internal__pv__CometUFICommentAvatarStickerAnimatedImagerelayprovider": False,
    "__relay_internal__pv__CometUFICommentActionLinksRewriteEnabledrelayprovider": True,
    "__relay_internal__pv__CometUFICommentActionLinkStableIDsrelayprovider": False,
    "__relay_internal__pv__ShowWorkplaceAgentAttributionrelayprovider": False,
    "__relay_internal__pv__CometUFIReactionsEnableShortNamerelayprovider": False,
    "__relay_internal__pv__CometUFISingleLineUFIrelayprovider": True,
    "__relay_internal__pv__CometFeedStory_enable_reactor_facepilerelayprovider": False,
    "__relay_internal__pv__CometFeedStory_enable_social_bubblesrelayprovider": False,
    "__relay_internal__pv__CometFeedStory_enable_post_permalink_white_space_clickrelayprovider": False,
    "__relay_internal__pv__TestPilotShouldIncludeDemoAdUseCaserelayprovider": False,
    "__relay_internal__pv__FBReels_deprecate_short_form_video_context_gkrelayprovider": True,
    "__relay_internal__pv__FBReels_enable_view_dubbed_audio_type_gkrelayprovider": True,
    "__relay_internal__pv__CometFeedShareMedia_shouldPrefetchShareImagerelayprovider": True,
    "__relay_internal__pv__CometImmersivePhotoCanUserDisable3DMotionrelayprovider": False,
    "__relay_internal__pv__WorkCometIsEmployeeGKProviderrelayprovider": False,
    "__relay_internal__pv__IsMergQAPollsrelayprovider": False,
    "__relay_internal__pv__FBReelsMediaFooter_comet_enable_reels_ads_gkrelayprovider": True,
    "__relay_internal__pv__relay_provider_comet_ufi_ssr_seo_deferrelayprovider": True,
    "__relay_internal__pv__FBReelsIFUTileContent_reelsIFUPlayOnHoverrelayprovider": True,
    "__relay_internal__pv__GroupsCometGYSJFeedItemHeightrelayprovider": 206,
    "__relay_internal__pv__StoriesShouldEnablePhotosensitiveContentWarningrelayprovider": False,
    "__relay_internal__pv__ShouldEnableBakedInTextStoriesrelayprovider": False,
    "__relay_internal__pv__StoriesShouldIncludeFbNotesrelayprovider": True,
    "__relay_internal__pv__groups_comet_use_glvrelayprovider": False,
    "__relay_internal__pv__GHLShouldChangeSponsoredAuctionDistanceFieldNamerelayprovider": True,
    "__relay_internal__pv__GHLShouldUseSponsoredAuctionLabelFieldNameV1relayprovider": True,
    "__relay_internal__pv__GHLShouldUseSponsoredAuctionLabelFieldNameV2relayprovider": False,
}


def build_share_variables(actor_id, source_type, post_id, content="", group_id=None):
    share_type = {"Group": 37, "Page": 22}.get(source_type)
    if share_type is None or not post_id:
        raise ValueError("Loại nguồn hoặc ID bài gốc không hợp lệ.")
    share_param = int(post_id) if post_id.isascii() and post_id.isdecimal() else post_id
    is_group = group_id is not None
    session_id = str(uuid.uuid4())
    payload = {
        "actor_id": actor_id,
        "client_mutation_id": "1",
        "composer_entry_point": "inline_composer" if is_group else "share_modal",
        "composer_source_surface": "group" if is_group else "feed_story",
        "composer_type": "group" if is_group else "share",
        "source": "WWW",
        "logging": {"composer_session_id": session_id},
        "message": {"ranges": [], "text": content},
        "event_share_metadata": {"surface": "newsfeed"},
        "is_tracking_encrypted": False,
        "navigation_data": None,
        "tracking": [],
        "attachments": [{"link": {
            "link_call_to_action_type": None,
            "link_preview_photo_id": None,
            "share_scrape_data": json.dumps({
                "share_type": share_type, "share_params": [share_param],
            }, separators=(",", ":")),
        }}],
    }
    if is_group:
        blocks = content.split("\n")
        payload.update(
            audience={"to_id": group_id},
            with_tags_ids=None,
            inline_activities=[],
            text_format_preset_id="0",
            group_flair={"flair_id": None},
            composed_text={
                "blocks": blocks,
                "block_depths": [0] * len(blocks),
                "block_types": [0] * len(blocks),
                "block_data": ["{}"] * len(blocks),
                "entities": ["[]"] * len(blocks),
                "entity_map": "{}",
                "inline_styles": ["[]"] * len(blocks),
            },
        )
    else:
        payload.update(
            idempotence_token=f"{session_id}_FEED",
            reshare_original_post=None if source_type == "Page" else "RESHARE_ORIGINAL_POST",
            audience={"privacy": {
                "allow": [], "deny": [], "base_state": "FRIENDS",
                "tag_expansion_state": "UNSPECIFIED",
            }},
        )
    return {
        **SHARE_RELAY_VARIABLES,
        "input": payload,
        "feedLocation": "GROUP" if is_group else "NEWSFEED",
        "renderLocation": "group" if is_group else "homepage_stream",
        "feedbackSource": 0 if is_group else 1,
        "groupID": None,
        "scale": 1,
        "privacySelectorRenderLocation": "COMET_STREAM",
        "useDefaultActor": False,
        "isFeed": not is_group,
        "isGroup": is_group,
        "isTimeline": False,
        "focusCommentID": None,
        "gridMediaWidth": None,
        "inviteShortLinkKey": None,
        "referringStoryRenderLocation": None,
        "checkPhotosToReelsUpsellEligibility": False,
        "isEvent": False,
        "isFunFactPost": False,
        "isFundraiser": False,
        "isPageNewsFeed": False,
        "isProfileReviews": False,
        "isSocialLearning": False,
        "isWorkSharedDraft": False,
    }


def interpret_share_response(response, group_id=None):
    if not isinstance(response, dict):
        return "Chưa xác nhận", None
    story = (((response.get("data") or {}).get("story_create") or {}).get("story") or {})
    if story.get("id") and story.get("url"):
        if group_id is not None and str((story.get("to") or {}).get("id")) != group_id:
            return "Chưa xác nhận đúng group", None
        return "Đã tạo bài", story["url"]
    if response.get("errors") or response.get("error") == "MISSING_AUTH_TOKENS":
        return "Thất bại", None
    return "Chưa xác nhận", None


def reel_share_candidates(body):
    """Find recommendation seed references in the streamed Relay response."""
    def scan(value):
        if isinstance(value, dict):
            candidate = value.get("recommendation_item_trigger_source")
            if isinstance(candidate, str) and candidate.isascii() and candidate.isdecimal():
                yield candidate
            for key, child in value.items():
                if key == "tracking" and isinstance(child, str):
                    try:
                        child = json.loads(child)
                    except ValueError:
                        continue
                yield from scan(child)
        elif isinstance(value, list):
            for child in value:
                yield from scan(child)

    decoder = json.JSONDecoder()
    offset = 0
    body = body.strip().removeprefix("for (;;);")
    candidates = set()
    while (offset := len(body) - len(body[offset:].lstrip())) < len(body):
        item, offset = decoder.raw_decode(body, offset)
        candidates.update(scan(item))
    return candidates


PAGE_POST_PATH = re.compile(r"/([\w.-]+)/posts/(pfbid[A-Za-z0-9]+)")


def parse_share_link(link):
    """Return the Facebook link type and its source reference."""
    url = urlsplit(link)
    if (
        url.scheme != "https"
        or url.netloc.lower() not in {"facebook.com", "www.facebook.com", "m.facebook.com"}
    ):
        raise ValueError("Vui lòng dán link HTTPS của Facebook.")
    path = url.path.rstrip("/")
    if re.fullmatch(r"/share/(?:[prv]/)?[A-Za-z0-9_-]+", path):
        return "short", url._replace(fragment="").geturl()
    group = re.fullmatch(r"/groups/[^/]+/permalink/([0-9]+)", path)
    if group:
        return "group", group.group(1)
    reel = re.fullmatch(r"/reel/([A-Za-z0-9_-]+)", path)
    if reel:
        return "reel", reel.group(1)
    story_ids = parse_qs(url.query).get("story_fbid", [])
    if PAGE_POST_PATH.fullmatch(path):
        return "permalink", link
    if path == "/permalink.php" and len(story_ids) == 1:
        return "permalink", link
    raise ValueError("Link chưa được hỗ trợ. Hãy dán link bài Group, permalink hoặc Reel.")


def permalink_share_candidates(body, story_fbid, page_id=None, page_slug=None):
    """Read explicit shareable post IDs paired with the requested permalink."""
    candidates = set()
    decoder = json.JSONDecoder()
    root_ids = set()
    if page_id or page_slug:
        for match in re.finditer(r'"result"\s*:\s*\{\s*"data"\s*:\s*\{\s*"node_v2"\s*:\s*(?=\{)', body):
            try:
                node, _ = decoder.raw_decode(body, match.end())
            except ValueError:
                continue
            if node.get("__typename") == "Story":
                root_ids.add(str(node.get("post_id")))
    for match in re.finditer(r'"shareable_from_perspective_of_feed_ufi"\s*:\s*(?=\{)', body):
        try:
            item, _ = decoder.raw_decode(body, match.end())
            url = urlsplit(item.get("url") or "")
        except (TypeError, ValueError):
            continue
        post_id = item.get("post_id")
        query = parse_qs(url.query)
        page_post = PAGE_POST_PATH.fullmatch(url.path.rstrip("/"))
        same_page = page_post and page_slug and page_post[1].casefold() == page_slug.casefold()
        matches_path = same_page and (page_post[2] == story_fbid or root_ids == {str(post_id)})
        matches_root = (page_id and root_ids == {str(post_id)}
                        and url.path == "/permalink.php" and query.get("id") == [page_id])
        if (url.hostname in {"www.facebook.com", "facebook.com", "m.facebook.com"}
                and (query.get("story_fbid") == [story_fbid] or matches_root or matches_path)
                and str(post_id).isascii() and str(post_id).isdecimal()):
            candidates.add(str(post_id))
    return candidates

# Persisted query dùng cho từng loại dữ liệu.
GROUP_MEMBERS_DOC_ID = "27114388448203693"
GROUP_MEMBERS_FRIENDLY_NAME = "GroupsCometMembersPageNewMembersSectionRefetchQuery"
THINGS_IN_COMMON_DOC_ID = "27277860175202851"
THINGS_IN_COMMON_FRIENDLY_NAME = (
    "GroupsCometMembersWithThingsInCommonCardPaginationQuery"
)
SEARCH_POSTS_DOC_ID = "39411546341825607"
SEARCH_POSTS_FRIENDLY_NAME = "SearchCometResultsPaginatedResultsQuery"
GROUP_POSTS_DOC_ID = "28356402754042733"
GROUP_POSTS_FRIENDLY_NAME = "GroupsCometFeedRegularStoriesPaginationQuery"
COMMENTS_DOC_ID = "40385465354432907"
COMMENTS_FRIENDLY_NAME = "CommentsListComponentsPaginationQuery"
REPLIES_DOC_ID = "40986702400914903"
REPLIES_FRIENDLY_NAME = "Depth1CommentsListPaginationQuery"
REACTIONS_DOC_ID = "29771866012403077"
REACTIONS_FRIENDLY_NAME = "CometUFIReactionsDialogTabContentRefetchQuery"

# ID của từng loại reaction. ``None`` tương ứng tab "Tất cả".
REACTION_TYPE_IDS = {
    "LIKE": "1635855486666999",
    "LOVE": "1678524932434102",
    "CARE": "613557422527858",
    "HAHA": "115940658764963",
    "WOW": "478547315650144",
    "SAD": "908563459236466",
    "ANGRY": "444813342392137",
}

# Các Relay provider variable bắt buộc của 2 persisted query bình luận.
COMMENT_RELAY_PROVIDER_VARIABLES = {
    "__relay_internal__pv__CometUFICommentActionLinksRewriteEnabledrelayprovider": True,
    "__relay_internal__pv__CometUFICommentAutoTranslationTyperelayprovider": "AUTO_TRANSLATE",
    "__relay_internal__pv__CometUFICommentAvatarStickerAnimatedImagerelayprovider": False,
    "__relay_internal__pv__IsWorkUserrelayprovider": False,
}

# Filter "Bài đăng gần đây" của trang Search. Facebook nhận filter dưới dạng
# chuỗi JSON đã serialize, không phải object.
RECENT_POSTS_FILTER = json.dumps(
    {"name": "recent_posts", "args": ""}, separators=(",", ":")
)

# Cùng filter nhưng ở dạng tham số `filters` trên URL trang Search, để phần
# trích xuất DOM cũng thấy đúng danh sách bài mới nhất.
RECENT_POSTS_URL_FILTER = base64.urlsafe_b64encode(
    json.dumps(
        {"recent_posts:0": RECENT_POSTS_FILTER}, separators=(",", ":")
    ).encode("utf-8")
).decode("ascii")


def merge_comment_stream(parts):
    """Apply Relay deferred object patches relative to the initial data object."""
    root = next((part for part in parts if isinstance(part, dict)
                 and "path" not in part and "data" in part), None)
    if root is None:
        return {"error": "MISSING_GRAPHQL_ROOT", "errors": [
            err for part in parts if isinstance(part, dict) for err in part.get("errors", [])
        ]}
    extensions = root.setdefault("extensions", {})
    extensions["ndjson_objects"] = len(parts)
    for part in parts:
        if not isinstance(part, dict) or part is root:
            continue
        if part.get("errors"):
            root.setdefault("errors", []).extend(part["errors"])
        if "is_final" in (part.get("extensions") or {}):
            extensions["is_final"] = part["extensions"]["is_final"]
        path = part.get("path")
        patch = part.get("data")
        if not isinstance(path, list) or not isinstance(patch, dict):
            continue
        target = root["data"]
        for key in path:
            if isinstance(target, dict) and isinstance(key, str):
                target = target.get(key)
            elif isinstance(target, list) and type(key) is int and 0 <= key < len(target):
                target = target[key]
            else:
                target = None
                break
        if isinstance(target, dict):
            target.update(patch)
    return root


def build_comments_variables(
    post_id: str,
    cursor: str = None,
    count: int = -1,
) -> dict:
    """Dựng variables cho trang bình luận đầu tiên/kế tiếp.

    Trang đầu tiên dùng ``cursor=None``. Facebook có thể trả trang gần nhất
    với ``commentsAfterCursor``; phần kiểm tra live nằm ở test/CLI.
    """
    variables = {
        "commentsAfterCount": int(count) if count is not None else None,
        "commentsAfterCursor": cursor,
        "commentsBeforeCount": None,
        "commentsBeforeCursor": None,
        "commentsIntentToken": None,
        "feedLocation": "POST_PERMALINK_DIALOG",
        "focusCommentID": None,
        "id": feedback_global_id(str(post_id)),
        "scale": 1,
        "targetDialect": None,
        "useDefaultActor": False,
    }
    variables.update(COMMENT_RELAY_PROVIDER_VARIABLES)
    variables["__relay_internal__pv__CometUFICommentActionLinkStableIDsrelayprovider"] = False
    variables["__relay_internal__pv__ShowWorkplaceAgentAttributionrelayprovider"] = False
    return variables


def build_replies_variables(
    post_id: str,
    parent_comment_id: str,
    expansion_token: str,
    cursor: str = None,
    *, feedback_id=None, feed_location="POST_PERMALINK_DIALOG",
) -> dict:
    """Dựng variables cho trang reply của một comment cha."""
    variables = {
        "clientKey": None,
        "expansionToken": expansion_token,
        "feedLocation": feed_location,
        "focusCommentID": None,
        "id": feedback_id or reply_feedback_global_id(
            str(post_id), str(parent_comment_id)
        ),
        "repliesAfterCount": None,
        "repliesAfterCursor": cursor,
        "repliesBeforeCount": None,
        "repliesBeforeCursor": None,
        "scale": 1,
        "useDefaultActor": False,
    }
    variables.update(COMMENT_RELAY_PROVIDER_VARIABLES)
    variables["__relay_internal__pv__CometUFICommentActionLinkStableIDsrelayprovider"] = False
    variables["__relay_internal__pv__ShowWorkplaceAgentAttributionrelayprovider"] = False
    return variables


def resolve_reaction_id(
    reaction_type: str = None,
    reaction_id: str = None,
) -> str | None:
    """Đổi tên loại reaction (LIKE/LOVE...) thành ID Facebook."""
    if reaction_id:
        return str(reaction_id)

    key = normalize_reaction_type(reaction_type)
    if key in {"", "ALL", "TAT CA", "TẤT CẢ"}:
        return None
    if key in REACTION_TYPE_IDS:
        return REACTION_TYPE_IDS[key]
    if key.isdigit():
        return key
    raise ValueError(f"Loại reaction không hỗ trợ: {reaction_type}")


def build_reactions_variables(
    post_id: str,
    cursor: str = None,
    count: int = 10,
    reaction_type: str = None,
    reaction_id: str = None,
    name_query: str = None,
) -> dict:
    """Dựng variables cho tab người thả reaction của một bài viết.

    Trang đầu dùng ``cursor=None``; các trang sau dùng ``end_cursor`` từ
    response trước. ``reaction_type=None`` tương ứng tab "Tất cả".
    """
    target_id = feedback_global_id(str(post_id))
    return {
        "count": int(count) if count is not None else 10,
        "cursor": cursor,
        "feedbackTargetID": target_id,
        "nameQuery": str(name_query).strip() if name_query else None,
        "reactionID": resolve_reaction_id(reaction_type, reaction_id),
        "scale": 1,
        "id": target_id,
    }


class GraphQLMixin:
    def resolve_short_share_link(self, link, timeout=10):
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.common.exceptions import TimeoutException

        kind, link = parse_share_link(link)
        if kind != "short":
            raise ValueError("Đây không phải link chia sẻ rút gọn.")
        self._open_share_source(link)

        def read_destination(driver):
            try:
                destination = parse_share_link(driver.current_url)
            except ValueError:
                return False
            return destination if destination[0] != "short" else False

        try:
            return WebDriverWait(self.driver, timeout).until(read_destination)
        except TimeoutException as error:
            raise ValueError(
                "Không mở được bài từ link rút gọn. Hãy mở link bằng tài khoản đang dùng "
                "rồi dán URL đầy đủ của bài."
            ) from error

    def _open_share_source(self, link):
        self.driver.execute_cdp_cmd("Network.enable", {})
        self.driver.get_log("performance")
        self.driver.get(link)

    def resolve_permalink_share_id(self, link, timeout=12, *, already_open=False):
        url = urlsplit(link)
        if parse_share_link(link)[0] != "permalink":
            raise ValueError("Vui lòng nhập link permalink.php hợp lệ của Facebook.")
        page_post = PAGE_POST_PATH.fullmatch(url.path.rstrip("/"))
        page_slug = page_post[1] if page_post else None
        story_fbid = page_post[2] if page_post else parse_qs(url.query)["story_fbid"][0]
        driver = self.driver
        if not already_open:
            self._open_share_source(url._replace(fragment="").geturl())
        page_ids = parse_qs(url.query).get("id", [])
        page_id = page_ids[0] if len(page_ids) == 1 else None
        candidates = permalink_share_candidates(driver.page_source, story_fbid, page_id, page_slug)
        if len(candidates) == 1:
            return candidates.pop()
        pending = set()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and len(candidates) < 2:
            for entry in driver.get_log("performance"):
                event = json.loads(entry["message"])["message"]
                params = event.get("params", {})
                request_id = params.get("requestId")
                if event["method"] == "Network.responseReceived":
                    response_url = urlsplit(params["response"]["url"])
                    if (response_url.hostname in {"facebook.com", "www.facebook.com", "m.facebook.com"}
                            and response_url.path in {url.path, "/permalink.php", "/api/graphql/"}):
                        pending.add(request_id)
                elif event["method"] == "Network.loadingFinished" and request_id in pending:
                    pending.discard(request_id)
                    try:
                        response = driver.execute_cdp_cmd(
                            "Network.getResponseBody", {"requestId": request_id},
                        )
                        body = response["body"]
                        if response.get("base64Encoded"):
                            body = base64.b64decode(body).decode("utf-8")
                        candidates.update(permalink_share_candidates(body, story_fbid, page_slug=page_slug))
                    except (WebDriverException, ValueError, KeyError):
                        continue
            time.sleep(0.25)
        if len(candidates) != 1:
            raise ValueError("Không xác định được ID Share từ permalink. Hãy nhập ID Share trực tiếp.")
        return candidates.pop()

    def resolve_reel_share_id(self, reel_id, timeout=12, *, already_open=False):
        if not reel_id or reel_id in {".", ".."}:
            raise ValueError("ID không hợp lệ.")
        driver = self.driver
        if not already_open:
            self._open_share_source(f"https://www.facebook.com/reel/{quote(reel_id, safe='')}/")
        deadline = time.monotonic() + timeout
        candidates = set()
        pending = set()
        while time.monotonic() < deadline:
            for entry in driver.get_log("performance"):
                event = json.loads(entry["message"])["message"]
                params = event.get("params", {})
                request_id = params.get("requestId")
                if event["method"] == "Network.requestWillBeSent":
                    request = params["request"]
                    url = urlsplit(request["url"])
                    if url.hostname != "www.facebook.com" or url.path != "/api/graphql/":
                        continue
                    try:
                        post_data = request.get("postData")
                        if not post_data and request.get("hasPostData"):
                            post_data = driver.execute_cdp_cmd(
                                "Network.getRequestPostData", {"requestId": request_id},
                            ).get("postData")
                        form = parse_qs(post_data or "")
                        if form.get("fb_api_req_friendly_name") != ["FBUnifiedVideoContainerQuery"]:
                            continue
                        variables = json.loads(form["variables"][0])
                        context = variables.get("video_feed_context_data") or {}
                        if str(context.get("seed_video_id")) == reel_id:
                            pending.add(request_id)
                    except (WebDriverException, ValueError, KeyError):
                        continue
                elif event["method"] == "Network.loadingFinished" and request_id in pending:
                    pending.discard(request_id)
                    try:
                        response = driver.execute_cdp_cmd(
                            "Network.getResponseBody", {"requestId": request_id},
                        )
                        body = response["body"]
                        if response.get("base64Encoded"):
                            body = base64.b64decode(body).decode("utf-8")
                        candidates.update(reel_share_candidates(body))
                    except (WebDriverException, ValueError, KeyError):
                        continue
            if len(candidates) > 1:
                break
            if len(candidates) == 1 and not pending:
                return candidates.pop()
            time.sleep(0.25)
        if len(candidates) != 1 or pending:
            raise ValueError("Không tìm được một ID Share duy nhất. Hãy nhập share_params trực tiếp.")
        return candidates.pop()

    def share_story_graphql(self, actor_id, source_type, post_id, content="", group_id=None):
        variables = build_share_variables(actor_id, source_type, post_id, content, group_id)
        record = {
            "operation": "ComposerStoryCreateMutation",
            "source_type": source_type,
            "source_post_id": post_id,
            "target_group_id": group_id,
        }
        try:
            response = self._execute_graphql(
                variables, "29516870347952028", record["operation"],
            )
            record["response"] = response
        except Exception as error:
            record["exception"] = type(error).__name__
            raise
        finally:
            try:
                self.log_raw_response(record)
            except OSError as error:
                print(f"[Share] Không ghi được log: {type(error).__name__}")
        status, url = interpret_share_response(response, group_id)
        if not url:
            detail = ""
            if isinstance(response, dict):
                error = response.get("error")
                if error in ("MISSING_AUTH_TOKENS", "JS_FETCH_TIMEOUT", "INVALID_JSON_RESPONSE"):
                    detail = f" ({error})"
                errors = response.get("errors")
                if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                    code = errors[0].get("code")
                    if isinstance(code, int) or (isinstance(code, str) and code.isascii() and code.isdecimal()):
                        detail = f" (GraphQL code={code})"
            print(f"[Share] post={post_id} target={group_id or 'personal'}: {status}{detail}")
        return status, url
    """Transport GraphQL: nhận response thô, không parse thành domain object."""

    def fetch_group_members(
        self,
        group_id: str,
        cursor: str = None,
        count: int = 10,
        doc_id: str = GROUP_MEMBERS_DOC_ID,
        friendly_name: str = GROUP_MEMBERS_FRIENDLY_NAME,
    ) -> dict:
        """Thực thi GraphQL request với doc_id và friendly_name linh hoạt (An toàn 100% thread)."""
        js_script = """
            const done = arguments[arguments.length - 1];
            const groupId = arguments[0];
            const cursor = arguments[1];
            const count = arguments[2];
            const docId = arguments[3];
            const friendlyName = arguments[4];

            try {
                const controller = new AbortController();
                const timeoutId = setTimeout(() => {
                    controller.abort();
                    done({ error: "JS_FETCH_TIMEOUT" });
                }, 10000);

                // 1. LẤY CÁC TOKEN BẢO MẬT (DTSG, USER_ID, LSD)
                let dtsgToken = "", userId = "", lsdToken = "";
                
                try { dtsgToken = (window.require && require('DTSGInitialData').token) || ""; } catch(e){}
                try { userId = (window.require && require('CurrentUserInitialData').USER_ID) || ""; } catch(e){}
                try { lsdToken = (window.require && require('LSD').token) || ""; } catch(e){}

                // Fallback qua Cookie nếu thiếu
                if (!dtsgToken) {
                    const m = document.cookie.match(/fb_dtsg=([^;]+)/);
                    if (m) dtsgToken = decodeURIComponent(m[1]);
                }
                if (!userId) {
                    const m = document.cookie.match(/c_user=([0-9]+)/);
                    if (m) userId = m[1];
                }

                if (!dtsgToken || !userId) {
                    clearTimeout(timeoutId);
                    return done({ error: "MISSING_AUTH_TOKENS" });
                }

                // 2. TÍNH JAZOEST
                let sum = 0;
                for (let i = 0; i < dtsgToken.length; i++) sum += dtsgToken.charCodeAt(i);
                const jazoest = '2' + sum;

                // 3. TỰ ĐỘNG LẤY TELEMETRY TỪ WINDOW (NẾU CÓ) ĐỂ TĂNG CONTENT-LENGTH LÊN 3000+ BYTES
                let rev = "", spinT = "";
                try { rev = (window.SiteData && window.SiteData.client_revision) || ""; } catch(e){}
                try { spinT = (window.Env && window.Env.start_time) || ""; } catch(e){}

                // 4. XÂY DỰNG PAYLOAD HOÀN CHỈNH
                const payloadMap = {
                    'av': userId,
                    '__user': userId,
                    'fb_dtsg': dtsgToken,
                    'jazoest': jazoest,
                    'lsd': lsdToken,
                    'fb_api_caller_class': 'RelayModern',
                    'fb_api_req_friendly_name': friendlyName,
                    'server_timestamps': 'true',
                    'doc_id': docId,
                    'variables': JSON.stringify({
                        'count': count,
                        'cursor': cursor ? cursor : null,
                        'groupID': groupId,
                        'recruitingGroupFilterNonCompliant': false,
                        'scale': 1,
                        'id': groupId
                    }),
                    '__a': '1',
                    '__comet_req': '15'
                };

                if (rev) payloadMap['__rev'] = rev;
                if (spinT) payloadMap['__spin_t'] = spinT;

                const payload = new URLSearchParams(payloadMap);

                // 5. GỬI FETCH CÓ CHỨA CÁC CUSTOM HEADERS X-
                fetch('https://www.facebook.com/api/graphql/', {
                    method: 'POST',
                    headers: { 
                        'Content-Type': 'application/x-www-form-urlencoded',
                        'X-Asbd-Id': '359341',
                        'X-Fb-Friendly-Name': friendlyName,
                        'X-Fb-Lsd': lsdToken
                    },
                    body: payload.toString(),
                    credentials: 'include',
                    signal: controller.signal
                })
                .then(async res => {
                    clearTimeout(timeoutId);
                    const text = await res.text();
                    const clean = text.replace(/^\\uFEFF/, '').trim();
                    try {
                        done(JSON.parse(clean));
                    } catch(jsonErr) {
                        // Một số response bị chia thành nhiều JSON object (NDJSON).
                        // Ghép riêng edges/page_info để parser vẫn dùng được.
                        try {
                            const lines = clean.split(/\\r?\\n/).map(s => s.trim()).filter(Boolean);
                            if (lines.length > 1) {
                                const objects = lines.map(line => JSON.parse(line));
                                const merged = { data: { serpResponse: { results: { edges: [] } } } };
                                for (const obj of objects) {
                                    const results = obj && obj.data && obj.data.serpResponse && obj.data.serpResponse.results;
                                    if (results && Array.isArray(results.edges)) {
                                        merged.data.serpResponse.results.edges.push(...results.edges);
                                    }
                                    if (results && results.page_info) {
                                        merged.data.serpResponse.results.page_info = results.page_info;
                                    }
                                    if (obj && obj.extensions) {
                                        merged.extensions = obj.extensions;
                                    }
                                }
                                return done(merged);
                            }
                        } catch (streamErr) {}

                        done({
                            error: "INVALID_JSON_RESPONSE",
                            parse_error: jsonErr.toString(),
                            raw: clean.substring(0, 2000),
                            raw_length: clean.length,
                            content_type: res.headers.get('content-type') || ''
                        });
                    }
                })
                .catch(err => {
                    clearTimeout(timeoutId);
                    if (err.name === 'AbortError') return;
                    done({ error: err.toString() });
                });

            } catch(topErr) {
                done({ error: "CRITICAL_JS_ERROR: " + topErr.toString() });
            }
        """
        return self.driver.execute_async_script(
            js_script,
            str(group_id),
            cursor,
            count,
            str(doc_id),
            str(friendly_name),
        )

    def fetch_group_feed_posts(
        self,
        group_id: str,
        cursor: str = None,
        count: int = 3,
        doc_id: str = GROUP_POSTS_DOC_ID,
        friendly_name: str = GROUP_POSTS_FRIENDLY_NAME,
        sorting_setting: str = "TOP_POSTS",
        feed_type: str = "DISCUSSION",
        youth_integrity_host_id: str | None = None,
    ) -> dict:
        """Gọi GraphQL feed bài viết trong group (Comet)."""
        if youth_integrity_host_id is None:
            youth_integrity_host_id = str(group_id)
        variables = {
            "count": int(count),
            "cursor": cursor,
            "feedLocation": "GROUP",
            "feedType": feed_type,
            "feedbackSource": 0,
            "filterTopicId": None,
            "focusCommentID": None,
            "privacySelectorRenderLocation": "COMET_STREAM",
            "referringStoryRenderLocation": None,
            "renderLocation": "group",
            "scale": 1,
            "sortingSetting": sorting_setting,
            "stream_initial_count": 1,
            "useDefaultActor": False,
            "youthIntegrityHostID": youth_integrity_host_id,
            "id": str(group_id),
            "__relay_internal__pv__GHLShouldChangeAdIdFieldNamerelayprovider": True,
            "__relay_internal__pv__GHLShouldChangeSponsoredDataFieldNamerelayprovider": True,
            "__relay_internal__pv__CometFeedStory_enable_reactor_facepilerelayprovider": False,
            "__relay_internal__pv__CometFeedStory_enable_social_bubblesrelayprovider": False,
            "__relay_internal__pv__CometFeedStory_enable_post_permalink_white_space_clickrelayprovider": False,
            "__relay_internal__pv__CometUFICommentActionLinksRewriteEnabledrelayprovider": True,
            "__relay_internal__pv__CometUFICommentAvatarStickerAnimatedImagerelayprovider": False,
            "__relay_internal__pv__IsWorkUserrelayprovider": False,
            "__relay_internal__pv__TestPilotShouldIncludeDemoAdUseCaserelayprovider": False,
            "__relay_internal__pv__FBReels_deprecate_short_form_video_context_gkrelayprovider": True,
            "__relay_internal__pv__CometUFI_dedicated_comment_routable_dialog_gkrelayprovider": True,
            "__relay_internal__pv__FBReels_enable_view_dubbed_audio_type_gkrelayprovider": True,
            "__relay_internal__pv__CometFeedShareMedia_shouldPrefetchShareImagerelayprovider": True,
            "__relay_internal__pv__CometFeedStory_should_use_action_link_story_cardrelayprovider": False,
            "__relay_internal__pv__CometGroupFeed_should_show_unseen_posts_bannerrelayprovider": True,
            "__relay_internal__pv__CometMediaViewerShareActionMigrationrelayprovider": True,
            "__relay_internal__pv__CometUFIShareActionMigrationrelayprovider": True,
            "__relay_internal__pv__CometUFIReactionsEnableShortNamerelayprovider": False,
            "__relay_internal__pv__CometUFISingleLineUFIrelayprovider": True,
            "__relay_internal__pv__StoriesShouldEnablePhotosensitiveContentWarningrelayprovider": False,
            "__relay_internal__pv__FBReelsIFUTileContent_reelsIFUPlayOnHoverrelayprovider": True,
            "__relay_internal__pv__CometImmersivePhotoCanUserDisable3DMotionrelayprovider": False,
            "__relay_internal__pv__GroupsCometGYSJFeedItemHeightrelayprovider": 206,
        }

        js_script = """
            const done = arguments[arguments.length - 1];
            const variablesJson = arguments[0];
            const docId = arguments[1];
            const friendlyName = arguments[2];

            try {
                const controller = new AbortController();
                const timeoutId = setTimeout(() => {
                    controller.abort();
                    done({ error: "JS_FETCH_TIMEOUT" });
                }, 15000);

                let dtsgToken = "", userId = "", lsdToken = "";
                try { dtsgToken = (window.require && require('DTSGInitialData').token) || ""; } catch(e){}
                try { userId = (window.require && require('CurrentUserInitialData').USER_ID) || ""; } catch(e){}
                try { lsdToken = (window.require && require('LSD').token) || ""; } catch(e){}

                if (!dtsgToken) {
                    const m = document.cookie.match(/fb_dtsg=([^;]+)/);
                    if (m) dtsgToken = decodeURIComponent(m[1]);
                }
                if (!userId) {
                    const m = document.cookie.match(/c_user=([0-9]+)/);
                    if (m) userId = m[1];
                }
                if (!dtsgToken || !userId) {
                    clearTimeout(timeoutId);
                    return done({ error: "MISSING_AUTH_TOKENS" });
                }

                let sum = 0;
                for (let i = 0; i < dtsgToken.length; i++) sum += dtsgToken.charCodeAt(i);
                const jazoest = '2' + sum;

                let rev = "", spinT = "";
                try { rev = (window.SiteData && window.SiteData.client_revision) || ""; } catch(e){}
                try { spinT = (window.Env && window.Env.start_time) || ""; } catch(e){}

                const payloadMap = {
                    'av': userId,
                    '__user': userId,
                    'fb_dtsg': dtsgToken,
                    'jazoest': jazoest,
                    'lsd': lsdToken,
                    'fb_api_caller_class': 'RelayModern',
                    'fb_api_req_friendly_name': friendlyName,
                    'server_timestamps': 'true',
                    'doc_id': docId,
                    'variables': variablesJson,
                    '__a': '1',
                    '__comet_req': '15',
                    '__crn': 'comet.fbweb.CometGroupDiscussionRoute'
                };
                if (rev) payloadMap['__rev'] = rev;
                if (spinT) payloadMap['__spin_t'] = spinT;

                const payload = new URLSearchParams(payloadMap);
                fetch('https://www.facebook.com/api/graphql/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/x-www-form-urlencoded',
                        'X-Asbd-Id': '359341',
                        'X-Fb-Friendly-Name': friendlyName,
                        'X-Fb-Lsd': lsdToken
                    },
                    body: payload.toString(),
                    credentials: 'include',
                    signal: controller.signal
                })
                .then(async res => {
                    clearTimeout(timeoutId);
                    const text = await res.text();
                    const clean = text.replace(/^\\uFEFF/, '').trim();
                    try {
                        done(JSON.parse(clean));
                    } catch(jsonErr) {
                        try {
                            const lines = clean.split(/\\r?\\n/).map(s => s.trim()).filter(Boolean);
                            if (lines.length > 1) {
                                const objects = lines.map(line => JSON.parse(line));
                                const merged = { data: { node: { __typename: "Group", group_feed: { edges: [], page_info: {} } } } };
                                let foundAny = false;
                                for (const obj of objects) {
                                    if (!obj || typeof obj !== 'object') continue;
                                    if (obj.extensions && !merged.extensions) {
                                        merged.extensions = obj.extensions;
                                    } else if (obj.extensions && merged.extensions) {
                                        if (obj.extensions.ndjson_objects) merged.extensions.ndjson_objects = obj.extensions.ndjson_objects;
                                        if (obj.extensions.is_final !== undefined) merged.extensions.is_final = obj.extensions.is_final;
                                    }

                                    // Check for page_info in defer labeled chunks
                                    if (obj.label && typeof obj.label === 'string' && obj.label.includes('page_info')) {
                                        const pi = obj.data && obj.data.page_info;
                                        if (pi) {
                                            foundAny = true;
                                            merged.data.node.group_feed.page_info = pi;
                                        }
                                    }

                                    const gf1 = obj && obj.data && obj.data.node && obj.data.node.group_feed;
                                    if (gf1 && Array.isArray(gf1.edges)) {
                                        foundAny = true;
                                        for (const e of gf1.edges) {
                                            const n = e && e.node;
                                            if (!n || typeof n !== 'object') continue;
                                            const t = n.__typename || '';
                                            if (t === 'GroupsSectionHeaderUnit' || t === 'GroupsFeedUnitHeader' || t === 'GroupsCometFeedUnitHeader' || t === 'GroupsSectionHeader') {
                                                continue;
                                            }
                                            if (t && t !== 'Story') {
                                                continue;
                                            }
                                            merged.data.node.group_feed.edges.push(e);
                                        }
                                        if (gf1.page_info) {
                                            merged.data.node.group_feed.page_info = gf1.page_info;
                                        }
                                    }

                                    // Labeled stream chunks with Story nodes directly
                                    if (obj.label && typeof obj.label === 'string' && obj.label.includes('GroupsCometFeedRegularStories')) {
                                        const nd = obj.data && obj.data.node;
                                        if (nd && typeof nd === 'object') {
                                            const t = nd.__typename || '';
                                            if (t === 'GroupsSectionHeaderUnit' || t === 'GroupsFeedUnitHeader' || t === 'GroupsCometFeedUnitHeader' || t === 'GroupsSectionHeader') {
                                                continue;
                                            }
                                            if (t === 'Story') {
                                                foundAny = true;
                                                merged.data.node.group_feed.edges.push({ node: nd, cursor: obj.data.cursor || obj.cursor || undefined });
                                            }
                                        }
                                        // Also check if cursor is at data level
                                        if (obj.data && obj.data.cursor && merged.data.node.group_feed.page_info) {
                                            if (!merged.data.node.group_feed.page_info.end_cursor && obj.data.cursor) {
                                                // some cases, but page_info comes from defer
                                            }
                                        }
                                    }
                                }
                                if (!merged.extensions) merged.extensions = {};
                                merged.extensions.ndjson_objects = objects.length;
                                if (foundAny) {
                                    return done(merged);
                                }
                                const withData = objects.find(obj => obj && obj.data);
                                if (withData) {
                                    if (!withData.extensions) withData.extensions = {};
                                    withData.extensions.ndjson_objects = objects.length;
                                    return done(withData);
                                }
                            }
                        } catch (streamErr) {}
                        done({
                            error: "INVALID_JSON_RESPONSE",
                            parse_error: jsonErr.toString(),
                            raw: clean.substring(0, 2000),
                            raw_length: clean.length,
                            content_type: res.headers.get('content-type') || ''
                        });
                    }
                })
                .catch(err => {
                    clearTimeout(timeoutId);
                    if (err.name === 'AbortError') return;
                    done({ error: err.toString() });
                });
            } catch(topErr) {
                done({ error: "CRITICAL_JS_ERROR: " + topErr.toString() });
            }
        """
        return self.driver.execute_async_script(
            js_script,
            json.dumps(variables, ensure_ascii=False),
            str(doc_id),
            str(friendly_name),
        )

    def fetch_search_posts(
        self,
        keyword: str,
        cursor: str = None,
        count: int = 10,
        doc_id: str = SEARCH_POSTS_DOC_ID,
        friendly_name: str = SEARCH_POSTS_FRIENDLY_NAME,
        recent_posts: bool = False,
    ) -> dict:
        """Gọi GraphQL Search giống cách ``fetch_group_members`` lấy token live.

        Không hardcode fb_dtsg/lsd/telemetry. Cursor là chuỗi end_cursor lấy từ
        ``data.serpResponse.results.page_info`` của response trước đó.

        ``recent_posts=True`` thêm filter ``recent_posts`` vào ``args.filters``
        để Facebook trả về bài mới nhất thay vì kết quả mặc định.
        """
        variables = {
            "allow_streaming": False,
            "args": {
                "callsite": "COMET_GLOBAL_SEARCH",
                "config": {
                    "exact_match": False,
                    "high_confidence_config": None,
                    "intercept_config": None,
                    "sts_disambiguation": None,
                    "watch_config": None,
                },
                "context": {"bsid": str(uuid.uuid4()), "tsid": None},
                "experience": {
                    "client_defined_experiences": ["ADS_PARALLEL_FETCH"],
                    "encoded_server_defined_params": None,
                    "fbid": None,
                    "type": "GLOBAL_SEARCH",
                },
                "filters": [RECENT_POSTS_FILTER] if recent_posts else [],
                "text": str(keyword or ""),
            },
            "count": int(count),
            "cursor": cursor,
            "feedLocation": "SEARCH",
            "feedbackSource": 23,
            "fetch_filters": True,
            "focusCommentID": None,
            "locale": None,
            "privacySelectorRenderLocation": "COMET_STREAM",
            "referringStoryRenderLocation": None,
            "renderLocation": "search_results_page",
            "scale": 1,
            "stream_initial_count": 0,
            "useDefaultActor": False,
            # Các Relay provider variable bắt buộc của persisted query. Thiếu
            # chúng Facebook trả missing_required_variable_value.
            "__relay_internal__pv__GHLShouldChangeAdIdFieldNamerelayprovider": True,
            "__relay_internal__pv__GHLShouldChangeSponsoredDataFieldNamerelayprovider": True,
            "__relay_internal__pv__CometFeedStory_enable_reactor_facepilerelayprovider": False,
            "__relay_internal__pv__CometFeedStory_enable_social_bubblesrelayprovider": False,
            "__relay_internal__pv__CometFeedStory_enable_post_permalink_white_space_clickrelayprovider": False,
            "__relay_internal__pv__CometUFICommentActionLinksRewriteEnabledrelayprovider": True,
            "__relay_internal__pv__CometUFICommentAvatarStickerAnimatedImagerelayprovider": False,
            "__relay_internal__pv__IsWorkUserrelayprovider": False,
            "__relay_internal__pv__TestPilotShouldIncludeDemoAdUseCaserelayprovider": False,
            "__relay_internal__pv__FBReels_deprecate_short_form_video_context_gkrelayprovider": True,
            "__relay_internal__pv__CometUFI_dedicated_comment_routable_dialog_gkrelayprovider": True,
            "__relay_internal__pv__FBReels_enable_view_dubbed_audio_type_gkrelayprovider": True,
            "__relay_internal__pv__CometFeedShareMedia_shouldPrefetchShareImagerelayprovider": True,
            "__relay_internal__pv__CometImmersivePhotoCanUserDisable3DMotionrelayprovider": False,
            "__relay_internal__pv__WorkCometIsEmployeeGKProviderrelayprovider": False,
            "__relay_internal__pv__IsMergQAPollsrelayprovider": False,
            "__relay_internal__pv__FBReelsMediaFooter_comet_enable_reels_ads_gkrelayprovider": True,
            "__relay_internal__pv__CometUFIReactionsEnableShortNamerelayprovider": False,
            "__relay_internal__pv__CometUFICommentAutoTranslationTyperelayprovider": "AUTO_TRANSLATE",
            "__relay_internal__pv__CometUFIShareActionMigrationrelayprovider": True,
            "__relay_internal__pv__CometUFISingleLineUFIrelayprovider": True,
            "__relay_internal__pv__relay_provider_comet_ufi_ssr_seo_deferrelayprovider": True,
            "__relay_internal__pv__FBReelsIFUTileContent_reelsIFUPlayOnHoverrelayprovider": True,
            "__relay_internal__pv__GroupsCometGYSJFeedItemHeightrelayprovider": 206,
            "__relay_internal__pv__StoriesShouldEnablePhotosensitiveContentWarningrelayprovider": False,
            "__relay_internal__pv__ShouldEnableBakedInTextStoriesrelayprovider": False,
            "__relay_internal__pv__StoriesShouldIncludeFbNotesrelayprovider": True,
        }

        js_script = """
            const done = arguments[arguments.length - 1];
            const variablesJson = arguments[0];
            const docId = arguments[1];
            const friendlyName = arguments[2];

            try {
                const controller = new AbortController();
                const timeoutId = setTimeout(() => {
                    controller.abort();
                    done({ error: "JS_FETCH_TIMEOUT" });
                }, 15000);

                let dtsgToken = "", userId = "", lsdToken = "";
                try { dtsgToken = (window.require && require('DTSGInitialData').token) || ""; } catch(e){}
                try { userId = (window.require && require('CurrentUserInitialData').USER_ID) || ""; } catch(e){}
                try { lsdToken = (window.require && require('LSD').token) || ""; } catch(e){}

                if (!dtsgToken) {
                    const m = document.cookie.match(/fb_dtsg=([^;]+)/);
                    if (m) dtsgToken = decodeURIComponent(m[1]);
                }
                if (!userId) {
                    const m = document.cookie.match(/c_user=([0-9]+)/);
                    if (m) userId = m[1];
                }
                if (!dtsgToken || !userId) {
                    clearTimeout(timeoutId);
                    return done({ error: "MISSING_AUTH_TOKENS" });
                }

                let sum = 0;
                for (let i = 0; i < dtsgToken.length; i++) sum += dtsgToken.charCodeAt(i);
                const jazoest = '2' + sum;

                let rev = "", spinT = "";
                try { rev = (window.SiteData && window.SiteData.client_revision) || ""; } catch(e){}
                try { spinT = (window.Env && window.Env.start_time) || ""; } catch(e){}

                const payloadMap = {
                    'av': userId,
                    '__user': userId,
                    'fb_dtsg': dtsgToken,
                    'jazoest': jazoest,
                    'lsd': lsdToken,
                    'fb_api_caller_class': 'RelayModern',
                    'fb_api_req_friendly_name': friendlyName,
                    'server_timestamps': 'true',
                    'doc_id': docId,
                    'variables': variablesJson,
                    '__a': '1',
                    '__comet_req': '15'
                };
                if (rev) payloadMap['__rev'] = rev;
                if (spinT) payloadMap['__spin_t'] = spinT;

                const payload = new URLSearchParams(payloadMap);
                fetch('https://www.facebook.com/api/graphql/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/x-www-form-urlencoded',
                        'X-Asbd-Id': '359341',
                        'X-Fb-Friendly-Name': friendlyName,
                        'X-Fb-Lsd': lsdToken
                    },
                    body: payload.toString(),
                    credentials: 'include',
                    signal: controller.signal
                })
                .then(async res => {
                    clearTimeout(timeoutId);
                    const text = await res.text();
                    const clean = text.replace(/^\\uFEFF/, '').trim();
                    try {
                        done(JSON.parse(clean));
                    } catch(jsonErr) {
                        // Một số response bị chia thành nhiều JSON object (NDJSON).
                        // Ghép riêng edges/page_info để parser vẫn dùng được.
                        try {
                            const lines = clean.split(/\\r?\\n/).map(s => s.trim()).filter(Boolean);
                            if (lines.length > 1) {
                                const objects = lines.map(line => JSON.parse(line));
                                const merged = { data: { serpResponse: { results: { edges: [] } } } };
                                for (const obj of objects) {
                                    const results = obj && obj.data && obj.data.serpResponse && obj.data.serpResponse.results;
                                    if (results && Array.isArray(results.edges)) {
                                        merged.data.serpResponse.results.edges.push(...results.edges);
                                    }
                                    if (results && results.page_info) {
                                        merged.data.serpResponse.results.page_info = results.page_info;
                                    }
                                    if (obj && obj.extensions) {
                                        merged.extensions = obj.extensions;
                                    }
                                }
                                return done(merged);
                            }
                        } catch (streamErr) {}

                        done({
                            error: "INVALID_JSON_RESPONSE",
                            parse_error: jsonErr.toString(),
                            raw: clean.substring(0, 2000),
                            raw_length: clean.length,
                            content_type: res.headers.get('content-type') || ''
                        });
                    }
                })
                .catch(err => {
                    clearTimeout(timeoutId);
                    if (err.name === 'AbortError') return;
                    done({ error: err.toString() });
                });
            } catch(topErr) {
                done({ error: "CRITICAL_JS_ERROR: " + topErr.toString() });
            }
        """
        return self.driver.execute_async_script(
            js_script,
            json.dumps(variables, ensure_ascii=False),
            str(doc_id),
            str(friendly_name),
        )

    def _execute_graphql(
        self,
        variables: dict,
        doc_id: str,
        friendly_name: str,
        timeout_seconds: int = 20,
        capture_raw: bool = False,
    ) -> dict:
        """Gửi một persisted query bất kỳ và trả JSON thô.

        Dùng chung token live giống ``fetch_search_posts``; không hardcode
        fb_dtsg/lsd. Response comments/replies của Facebook là một JSON object,
        nhưng vẫn có fallback đọc NDJSON để tránh lỗi khi Facebook stream.
        """
        js_script = """
            const done = arguments[arguments.length - 1];
            const variablesJson = arguments[0];
            const docId = arguments[1];
            const friendlyName = arguments[2];
            const timeoutMs = arguments[3];

            try {
                const controller = new AbortController();
                const timeoutId = setTimeout(() => {
                    controller.abort();
                    done({ error: "JS_FETCH_TIMEOUT" });
                }, timeoutMs);

                let dtsgToken = "", userId = "", lsdToken = "";
                try { dtsgToken = (window.require && require('DTSGInitialData').token) || ""; } catch(e){}
                try { userId = (window.require && require('CurrentUserInitialData').USER_ID) || ""; } catch(e){}
                try { lsdToken = (window.require && require('LSD').token) || ""; } catch(e){}

                if (!dtsgToken) {
                    const m = document.cookie.match(/fb_dtsg=([^;]+)/);
                    if (m) dtsgToken = decodeURIComponent(m[1]);
                }
                if (!userId) {
                    const m = document.cookie.match(/c_user=([0-9]+)/);
                    if (m) userId = m[1];
                }
                if (!dtsgToken || !userId) {
                    clearTimeout(timeoutId);
                    return done({ error: "MISSING_AUTH_TOKENS" });
                }

                let sum = 0;
                for (let i = 0; i < dtsgToken.length; i++) sum += dtsgToken.charCodeAt(i);
                const jazoest = '2' + sum;

                let rev = "", spinT = "";
                try { rev = (window.SiteData && window.SiteData.client_revision) || ""; } catch(e){}
                try { spinT = (window.Env && window.Env.start_time) || ""; } catch(e){}

                const payloadMap = {
                    'av': userId,
                    '__user': userId,
                    'fb_dtsg': dtsgToken,
                    'jazoest': jazoest,
                    'lsd': lsdToken,
                    'fb_api_caller_class': 'RelayModern',
                    'fb_api_req_friendly_name': friendlyName,
                    'server_timestamps': 'true',
                    'doc_id': docId,
                    'variables': variablesJson,
                    '__a': '1',
                    '__comet_req': '15'
                };
                if (rev) payloadMap['__rev'] = rev;
                if (spinT) payloadMap['__spin_t'] = spinT;

                const payload = new URLSearchParams(payloadMap);
                fetch('https://www.facebook.com/api/graphql/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/x-www-form-urlencoded',
                        'X-Asbd-Id': '359341',
                        'X-Fb-Friendly-Name': friendlyName,
                        'X-Fb-Lsd': lsdToken
                    },
                    body: payload.toString(),
                    credentials: 'include',
                    signal: controller.signal
                })
                .then(async res => {
                    const text = await res.text();
                    clearTimeout(timeoutId);
                    const finish = parsed => done(arguments[4] ? {
                        parsed_response: parsed,
                        raw_response: text,
                        http_status: res.status,
                        content_type: res.headers.get('content-type') || ''
                    } : parsed);
                    const clean = text.replace(/^\\uFEFF/, '').trim();
                    try {
                        finish(JSON.parse(clean));
                    } catch(jsonErr) {
                        try {
                            const lines = clean.split(/\\r?\\n/).map(s => s.trim()).filter(Boolean);
                            if (lines.length > 1) {
                                const objects = lines.map(line => JSON.parse(line));
                                if (arguments[4]) return finish({relay_parts: objects});
                                const withData = objects.find(obj => obj && obj.data);
                                if (withData) {
                                    if (!withData.extensions) withData.extensions = {};
                                    withData.extensions.ndjson_objects = objects.length;
                                    return finish(withData);
                                }
                            }
                        } catch (streamErr) {}

                        finish({
                            error: "INVALID_JSON_RESPONSE",
                            parse_error: jsonErr.toString(),
                            raw: clean.substring(0, 2000),
                            raw_length: clean.length,
                            content_type: res.headers.get('content-type') || ''
                        });
                    }
                })
                .catch(err => {
                    clearTimeout(timeoutId);
                    if (err.name === 'AbortError') return;
                    done({ error: err.toString() });
                });
            } catch(topErr) {
                done({ error: "CRITICAL_JS_ERROR: " + topErr.toString() });
            }
        """
        return self.driver.execute_async_script(
            js_script,
            json.dumps(variables, ensure_ascii=False),
            str(doc_id),
            str(friendly_name),
            int(timeout_seconds * 1000),
            capture_raw,
        )

    def _execute_comment_query(self, post_id, variables, doc_id, friendly_name):
        import time
        started = time.perf_counter()
        record = {"operation": friendly_name, "post_id": post_id, "doc_id": doc_id,
                  "variables": variables}
        try:
            response = self._execute_graphql(variables, doc_id, friendly_name, capture_raw=True)
            record["request_ms"] = round((time.perf_counter() - started) * 1000, 2)
            parse_started = time.perf_counter()
            if isinstance(response, dict) and "parsed_response" in response:
                record.update({key: response[key] for key in ("raw_response", "http_status", "content_type")})
                response = response["parsed_response"]
                if isinstance(response, dict) and "relay_parts" in response:
                    response = merge_comment_stream(response["relay_parts"])
            record["response"] = response
            record["merge_ms"] = round((time.perf_counter() - parse_started) * 1000, 2)
            return response
        except Exception as error:
            record["exception"] = type(error).__name__
            raise
        finally:
            record["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
            logger = getattr(self, "log_raw_response", None)
            if logger:
                try:
                    logger(record)
                except OSError as error:
                    print(f"[GraphQL] Không ghi được log {friendly_name}: {error}")

    def fetch_comments_page(
        self,
        post_id: str,
        cursor: str = None,
        count: int = -1,
        doc_id: str = COMMENTS_DOC_ID,
        friendly_name: str = COMMENTS_FRIENDLY_NAME,
    ) -> dict:
        """Lấy một trang bình luận top-level của bài viết/reel."""
        print(
            f"[GraphQL] Comments request: post_id={post_id}, "
            f"cursor={(str(cursor)[:24] + '...') if cursor and len(str(cursor)) > 24 else (cursor or 'first')}, "
            f"count={count}"
        )
        variables = build_comments_variables(post_id, cursor=cursor, count=count)
        response = self._execute_comment_query(post_id, variables, doc_id, friendly_name)
        if isinstance(response, dict) and response.get("error"):
            print(f"[GraphQL] Comments response lỗi: {response.get('error')}")
        return response

    def fetch_replies_page(
        self,
        post_id: str,
        parent_comment_id: str,
        expansion_token: str,
        cursor: str = None,
        doc_id: str = REPLIES_DOC_ID,
        friendly_name: str = REPLIES_FRIENDLY_NAME,
        *, feedback_id=None, feed_location="POST_PERMALINK_DIALOG",
    ) -> dict:
        """Lấy một trang reply của comment cha."""
        print(
            f"[GraphQL] Replies request: post_id={post_id}, "
            f"parent={parent_comment_id}, "
            f"cursor={(str(cursor)[:24] + '...') if cursor and len(str(cursor)) > 24 else (cursor or 'first')}"
        )
        variables = build_replies_variables(
            post_id,
            parent_comment_id,
            expansion_token,
            cursor=cursor,
            feedback_id=feedback_id, feed_location=feed_location,
        )
        response = self._execute_comment_query(post_id, variables, doc_id, friendly_name)
        if isinstance(response, dict) and response.get("error"):
            print(f"[GraphQL] Replies response lỗi: {response.get('error')}")
        return response

    def fetch_reactions_page(
        self,
        post_id: str,
        cursor: str = None,
        count: int = 10,
        reaction_type: str = None,
        reaction_id: str = None,
        name_query: str = None,
        doc_id: str = REACTIONS_DOC_ID,
        friendly_name: str = REACTIONS_FRIENDLY_NAME,
    ) -> dict:
        """Lấy một trang người thả reaction/like của bài viết."""
        print(
            f"[GraphQL] Reactions request: post_id={post_id}, "
            f"cursor={(str(cursor)[:24] + '...') if cursor and len(str(cursor)) > 24 else (cursor or 'first')}, "
            f"count={count}, reaction={reaction_type or reaction_id or 'all'}"
        )
        variables = build_reactions_variables(
            post_id,
            cursor=cursor,
            count=count,
            reaction_type=reaction_type,
            reaction_id=reaction_id,
            name_query=name_query,
        )
        response = self._execute_comment_query(post_id, variables, doc_id, friendly_name)
        if isinstance(response, dict) and response.get("error"):
            print(
                f"[GraphQL] Reactions response lỗi: {response.get('error')}"
            )
        return response
