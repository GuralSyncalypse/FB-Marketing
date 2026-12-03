"""Paste PNG images into the focused chat composer through Chrome's clipboard."""
import base64
from io import BytesIO

from PIL import Image, ImageOps
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait


def image_png_base64(path):
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def paste_chat_images(driver, editor, paths, prepared=None):
    stage = {"name": "đọc ảnh"}
    try:
        _paste_chat_images(driver, editor, paths, stage, prepared)
    except Exception as error:
        raise RuntimeError(f"Bước {stage['name']}: {type(error).__name__}: {error}") from error


def _paste_chat_images(driver, editor, paths, stage, prepared=None):
    # Validate all files before changing the composer or clipboard.
    images = prepared if prepared is not None else [image_png_base64(path) for path in paths]
    if not images:
        return
    stage["name"] = "cấp quyền clipboard"
    driver.execute_cdp_cmd("Browser.grantPermissions", {
        "origin": "https://www.facebook.com",
        "permissions": ["clipboardReadWrite", "clipboardSanitizedWrite"],
    })
    stage["name"] = "tìm vùng chat"
    scope = driver.execute_script("""
        const editor = arguments[0];
        const explicit = editor.closest('[role="dialog"], [data-pagelet^="ChatTab"]');
        if (explicit) return explicit;

        // Only use ancestors to observe the pasted preview; no upload button needed.
        const editable = '[contenteditable="true"], [role="textbox"], textarea';
        let node = editor.parentElement;
        let scope = node || editor;
        for (let depth = 0; node && depth < 16; depth++, node = node.parentElement) {
            if (node === document.body || node === document.documentElement) break;
            const others = Array.from(node.querySelectorAll(editable)).filter(el =>
                el !== editor && !el.contains(editor) && !editor.contains(el) &&
                el.getClientRects().length > 0);
            // Never use a shared container containing another chat composer.
            if (others.length) break;
            scope = node;
        }
        return scope;
    """, editor)

    def previews():
        return driver.execute_script("""
            return Array.from(arguments[0].querySelectorAll('img'))
                .filter(img => img.complete && img.naturalWidth > 0 &&
                    ((img.currentSrc || img.src).startsWith('blob:') ||
                     (img.currentSrc || img.src).startsWith('data:image/')))
                .map(img => img.currentSrc || img.src);
        """, scope)

    for index, encoded in enumerate(images, 1):
        stage["name"] = f"đọc ảnh xem trước ({index}/{len(images)})"
        before = previews()
        stage["name"] = f"focus hộp chat ({index}/{len(images)})"
        editor.click()
        stage["name"] = f"ghi clipboard ({index}/{len(images)})"
        error = driver.execute_async_script("""
            const done = arguments[arguments.length - 1];
            let finished = false;
            const finish = value => {
                if (!finished) { finished = true; clearTimeout(timer); done(value); }
            };
            const timer = setTimeout(() => finish('Clipboard timeout sau 10 giây'), 10000);
            try {
            const bytes = Uint8Array.from(atob(arguments[0]), c => c.charCodeAt(0));
            navigator.clipboard.write([new ClipboardItem({
                'image/png': new Blob([bytes], {type: 'image/png'})
            })]).then(() => finish(null), e => finish(String(e)));
            } catch (e) { finish(String(e)); }
        """, encoded)
        if error:
            raise RuntimeError(f"Không sao chép được ảnh: {error}")
        stage["name"] = f"dán Ctrl+V ({index}/{len(images)})"
        editor.send_keys(Keys.CONTROL, "v")
        editor.send_keys(Keys.NULL)
        def attachment_ready(_):
            current = previews()
            added = any(current.count(src) > before.count(src) for src in current)
            uploading = driver.execute_script(
                "return !!arguments[0].querySelector('[role=progressbar], [aria-busy=true]');", scope
            )
            return added and not uploading

        stage["name"] = f"chờ ảnh đính kèm ({index}/{len(images)})"
        WebDriverWait(driver, 20).until(
            attachment_ready,
            message="Không thấy ảnh đính kèm sau khi dán vào chat",
        )
