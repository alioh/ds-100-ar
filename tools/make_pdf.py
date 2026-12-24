"""Make the PDF version of the book.

1. Build the site with the print page included:
       bundle exec jekyll build --unpublished -d _pdf_site
2. pip install playwright pymupdf pillow   (Microsoft Edge must be installed)
3. python tools/make_pdf.py _pdf_site PrinciplesandTechniquesofDataScience-Arabic.pdf
"""
import base64
import functools
import http.server
import io
import sys
import threading
from pathlib import Path

import pymupdf
from PIL import Image, ImageStat
from playwright.sync_api import sync_playwright

site, output = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def still_frame(path):
    """The clearest frame near the middle of an animation, as PNG."""
    gif = Image.open(path)
    count = getattr(gif, "n_frames", 1)
    frames = []
    for part in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8, 0.1, 0.9, 0.97):
        gif.seek(min(int(count * part), count - 1))
        frame = gif.convert("RGB")
        frames.append((ImageStat.Stat(frame.convert("L")).stddev[0], frame))
    clearest = max(score for score, _ in frames)
    best = next(frame for score, frame in frames if score > clearest * 0.9)
    data = io.BytesIO()
    best.save(data, "PNG")
    return data.getvalue()


def print_pdf(page):
    return page.pdf(prefer_css_page_size=True, print_background=True, outline=True, tagged=True)


def page_numbers(data):
    with pymupdf.open(stream=data) as doc:
        return {name: d["page"] + 1 for name, d in doc.resolve_names().items()}, len(doc)


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
threading.Thread(target=server.serve_forever, daemon=True).start()

with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge")
    page = browser.new_page(viewport={"width": 643, "height": 1000}, device_scale_factor=2)
    page.set_default_timeout(150_000)
    page.route("**/*.gif", lambda r: r.fulfill(
        body=still_frame(site / r.request.url.split("/", 3)[3]), content_type="image/png"))
    page.emulate_media(media="print")
    page.goto(f"http://127.0.0.1:{server.server_port}/print.html", wait_until="load")
    page.wait_for_function("window.mathReady === true")
    page.evaluate("document.fonts.ready.then(() => 1)")

    # Interactive maps become pictures
    for frame in page.query_selector_all("iframe"):
        html = base64.b64decode(frame.get_attribute("src").split("base64,", 1)[1]).decode("utf-8")
        view = browser.new_page(viewport={"width": 900, "height": 540}, device_scale_factor=1.5)
        view.set_content(html, wait_until="networkidle")
        view.wait_for_timeout(1500)
        shot = base64.b64encode(view.screenshot(type="png")).decode()
        view.close()
        page.evaluate("""([el, data]) => { const p = document.createElement('p'), i = new Image();
            p.className = 'figure'; i.src = 'data:image/png;base64,' + data; i.alt = 'خريطة'; p.append(i);
            el.parentElement.parentElement.replaceWith(p); return i.decode(); }""", [frame, shot])

    print("shrunk to fit:", page.evaluate("fitToPage()"))
    print("broken images:", page.evaluate("[...document.images].filter(i => !i.naturalWidth).map(i => i.src)"))
    print("links without a target:", page.evaluate("[...document.querySelectorAll('[data-missing]')].map(a => a.dataset.missing)"))
    print("math errors:", page.evaluate("document.querySelectorAll('.merror, .mjx-merror').length"))

    # The first pass finds the page numbers, the second prints them in the contents
    numbers, _ = page_numbers(print_pdf(page))
    page.evaluate("n => setPages(n)", numbers)
    data = print_pdf(page)
    title = page.title()
    author = page.get_attribute("meta[name=author]", "content")
    browser.close()

final, count = page_numbers(data)
moved = [k for k in numbers if final.get(k) != numbers[k]]
print("pages:", count, "| contents entries off:", len(moved))
doc = pymupdf.open(stream=data)
doc.set_metadata({**doc.metadata, "title": title, "author": author, "subject": "Data 100", "keywords": "علم البيانات, Data 100, Python"})
doc.save(output, garbage=3, deflate=True, use_objstms=1)
print("saved", output.name, round(output.stat().st_size / 1e6, 1), "MB")
