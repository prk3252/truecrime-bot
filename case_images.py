"""Finds a picture related to each court case.

Order:
  1. Your own photo, if cases.json has "image" and the file exists.
  2. A freely licensed photo of the courthouse from Wikimedia Commons
     (searched with "image_search" if you set it, otherwise the court's name).
     Only CC0 / public domain / CC BY / CC BY-SA photos are used, and the credit
     the license requires is returned so it goes in the video description.
  3. A "case file" card drawn from the case details (court, case name, outcome).
"""
import io, json, re, urllib.parse, urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

UA = "court-case-shorts-bot/1.0 (personal YouTube channel)"
OK_LICENSES = re.compile(r"^(cc0|public domain|pd|cc by(-sa)? [0-9.]+)", re.I)
API = "https://commons.wikimedia.org/w/api.php"


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def _strip_html(s):
    return re.sub(r"<[^>]+>", "", s or "").strip()


def pick_commons(data):
    """From a Commons API response, pick the best freely licensed photo."""
    pages = sorted((data.get("query") or {}).get("pages", {}).values(),
                   key=lambda p: p.get("index", 99))
    for p in pages:
        info = (p.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        lic = _strip_html(meta.get("LicenseShortName", {}).get("value"))
        if not OK_LICENSES.match(lic):
            continue
        if info.get("width", 0) < 800 or info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        artist = _strip_html(meta.get("Artist", {}).get("value")) or "Unknown"
        return {
            "url": info.get("thumburl") or info["url"],
            "credit": f'Photo: "{p["title"].removeprefix("File:")}" by {artist}, '
                      f'{lic}, via Wikimedia Commons ({info.get("descriptionurl", "")})',
        }
    return None


def search_commons(query):
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": "6", "gsrlimit": "10",
        "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "1600",
    }
    data = json.loads(_get(API + "?" + urllib.parse.urlencode(params)))
    return pick_commons(data)


# ------------------------------------------------------------------ case card
def _font(path, size):
    return ImageFont.truetype(path, size)


def _wrap(draw, text, font, max_w):
    lines, line = [], ""
    for w in text.split():
        t = (line + " " + w).strip()
        if draw.textlength(t, font=font) <= max_w:
            line = t
        else:
            lines.append(line); line = w
    return lines + [line] if line else lines


def case_card(case, out_path, size=(1080, 960)):
    W, H = size
    serif_b = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"
    serif = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
    sans_b = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

    img = Image.new("RGB", (W, H), (34, 26, 20))
    d = ImageDraw.Draw(img)
    # wood-panel stripes, like a courtroom wall
    for x in range(0, W, 90):
        d.rectangle((x, 0, x + 86, H), fill=(52, 38, 28))
    # courthouse columns icon
    cx, top = W // 2, 70
    gold = (201, 164, 92)
    d.polygon([(cx - 170, top + 70), (cx, top), (cx + 170, top + 70)], fill=gold)
    d.rectangle((cx - 180, top + 78, cx + 180, top + 96), fill=gold)
    for i in range(5):
        x = cx - 150 + i * 75
        d.rectangle((x - 14, top + 104, x + 14, top + 230), fill=gold)
    d.rectangle((cx - 190, top + 238, cx + 190, top + 260), fill=gold)

    # paper "case file"
    px0, py0, px1, py1 = 90, 370, W - 90, H - 60
    d.rectangle((px0 + 10, py0 + 10, px1 + 10, py1 + 10), fill=(15, 10, 8))
    d.rectangle((px0, py0, px1, py1), fill=(240, 232, 214))
    ink = (30, 30, 30)
    y = py0 + 36
    for line in _wrap(d, case["case_name"].upper().replace(" V. ", " v. "),_font(serif_b, 44), px1 - px0 - 80):
        d.text((W // 2, y), line, font=_font(serif_b, 44), fill=ink, anchor="ma"); y += 56
    y += 8
    for line in _wrap(d, case["court"], _font(serif, 30), px1 - px0 - 80):
        d.text((W // 2, y), line, font=_font(serif, 30), fill=(70, 70, 70), anchor="ma"); y += 40
    d.line((px0 + 60, y + 14, px1 - 60, y + 14), fill=(150, 140, 120), width=2)
    d.text((W // 2, y + 34), "Decided " + case["decided"], font=_font(serif, 28),
           fill=(70, 70, 70), anchor="ma")

    # red outcome stamp, rotated
    word = case["outcome"].upper()
    sf = _font(sans_b, 78)
    tw = int(d.textlength(word, font=sf)) + 60
    stamp = Image.new("RGBA", (tw, 120), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    red = (178, 34, 34, 235)
    sd.rectangle((4, 4, tw - 4, 116), outline=red, width=8)
    sd.text((tw // 2, 60), word, font=sf, fill=red, anchor="mm")
    stamp = stamp.rotate(-8, expand=True, resample=Image.BICUBIC)
    img.paste(stamp, ((W - stamp.width) // 2, py1 - stamp.height - 30), stamp)
    img.save(out_path)


# ------------------------------------------------------------------ main entry
def get_case_image(case, root, out_dir):
    """Returns (image_path, credit_or_None). Saves fetched images in images/."""
    own = case.get("image")
    if own and (Path(root) / own).exists():
        return Path(root) / own, None

    # Try the most case-specific place first (crime scene area, landmark, town),
    # then the courthouse. Queries name places, never people.
    queries = list(case.get("image_searches") or [])
    if case.get("image_search"):
        queries.append(case["image_search"])
    if case.get("court"):
        queries.append(case["court"])
    for query in dict.fromkeys(q for q in queries if q):
        try:
            hit = search_commons(query)
            if hit:
                path = Path(root) / "images" / f"{case['id']}_commons.jpg"
                Image.open(io.BytesIO(_get(hit["url"]))).convert("RGB").save(path, quality=92)
                print(f"  photo for {case['id']} from query: {query}")
                return path, hit["credit"]
        except Exception as e:  # network trouble -> try the next query
            print(f"  (Commons search failed for {case['id']} / {query}: {e})")

    path = Path(out_dir) / f"{case['id']}_card.png"
    case_card(case, path)
    return path, None
