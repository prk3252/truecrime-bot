"""
True-crime Shorts bot.

  python bot.py draft     -> Claude writes the text for every "pending" case and
                             draws the post picture into drafts/ (status -> "needs_canva")
  (Claude scheduled task)  -> puts the picture into a copy of the Canva design, exports
                             it, saves the link (status -> "exported")
  python bot.py fetch     -> downloads the Canva video into drafts/ (status -> "drafted")
  python bot.py approve ID-> mark a reviewed draft as ready to post
  python bot.py post      -> uploads the NEXT ready post to YouTube Shorts
  python bot.py render ID -> re-render one case's video from its saved text (after edits)

The scheduler (GitHub Actions or cron) runs `draft` + `post` 5 times a day.
"""
import json, os, re, subprocess, sys, textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).parent
CFG = json.loads((ROOT / "config.json").read_text())
CASES_FILE = ROOT / "cases.json"
DRAFTS = ROOT / "drafts"
W, H = 1080, 1920


def load_cases():
    return json.loads(CASES_FILE.read_text())


def save_cases(cases):
    CASES_FILE.write_text(json.dumps(cases, indent=2, ensure_ascii=False))


# ---------------------------------------------------------------- 1. writing
COURT_FIELDS = ["court", "case_name", "outcome", "decided"]
ALLOWED_OUTCOMES = {"convicted", "acquitted", "sentenced", "plea deal",
                    "mistrial", "dismissed", "civil verdict", "appeal decided"}


def court_problems(case):
    """Return a list of reasons this isn't a court case we can post, or []."""
    probs = [f"missing '{f}'" for f in COURT_FIELDS if not str(case.get(f, "")).strip()]
    if case.get("outcome") and case["outcome"].lower() not in ALLOWED_OUTCOMES:
        probs.append(f"outcome must be one of: {', '.join(sorted(ALLOWED_OUTCOMES))}")
    return probs


PROMPT = """You write the on-screen text for a short video about a COURT CASE.
This channel only covers cases decided in a court of law: a trial, verdict,
sentencing, plea, dismissal or appeal. Unsolved crimes, missing-person cases,
open investigations, rumours and cases with no court outcome are NOT allowed.

COURT: {court}
CASE: {case_name}
OUTCOME: {outcome} ({decided})
FACTS:
{facts}

First decide: do these facts describe a case that was decided in court?
If not, return only {{"court_case": false, "reason": "..."}}.

Otherwise use ONLY the facts above. Do not add, guess or exaggerate anything:
no new dates, numbers, quotes, motives or "twists". If a fact isn't listed,
leave it out. Name the court and the outcome in the text.

Return JSON only, with these keys:
"court_case": true
"overlay": 70-95 words in this style: open with the year and place, say what
  happened, the key evidence, the verdict and sentence. Mark emphasis with
  **bold** for a few key words, ***bold italic*** for the person's name, and
  __underlined bold italic__ for the outcome phrase. End with a one-line teaser
  question that is true to the facts, then "**Subscribe for more!**"
"title": a short YouTube title, under 55 characters, with NO hashtags
"description": 2-3 factual sentences, then "Source: {source}". NO hashtags.
"""


MUST_TAGS = ["#shorts", "#viral", "#news"]          # always in the title
EXTRA_TAGS = ["#crime", "#law", "#court"]           # added to the title if they fit
TITLE_LIMIT = 100                                   # YouTube's maximum


def add_hashtags(text):
    """Puts the hashtags in the title and description. Done in code, not by the AI,
    so they are always there."""
    title = re.sub(r"\s*#\w+", "", text["title"]).strip()
    tags = MUST_TAGS + EXTRA_TAGS
    # drop optional tags from the end until the title fits
    while len(title + " " + " ".join(tags)) > TITLE_LIMIT and len(tags) > len(MUST_TAGS):
        tags.pop()
    # if even the 3 must-have tags don't fit, shorten the title words instead
    room = TITLE_LIMIT - len(" " + " ".join(tags))
    if len(title) > room:
        title = title[:room - 3].rsplit(" ", 1)[0] + "..."
    text["title"] = title + " " + " ".join(tags)

    desc = re.sub(r"(\s*#\w+)+\s*$", "", text["description"]).rstrip()
    text["description"] = desc + "\n\n" + " ".join(MUST_TAGS + EXTRA_TAGS)
    return text


SCORE_PROMPT = """You grade YouTube Shorts text for how likely it is to stop a
viewer scrolling and keep them watching. Score 1-10 on: a gripping first line,
clear stakes, a surprising detail early, tight wording, strong emphasis words,
and an ending question that makes people comment. A 9 or 10 must be excellent
on all of them.

If the score is below {target}, rewrite it to score higher. The rewrite must use
ONLY these facts, with nothing added, guessed or exaggerated, and keep the same
**bold**, ***name*** and __outcome__ markup and the 70-95 word length:
{facts}

CURRENT:
{current}

Return JSON only: {{"score": n, "why": "one sentence",
"overlay": "...", "title": "..."}}  (overlay/title = rewritten, or unchanged if
the score is already {target}+)"""


def _ask(client, prompt):
    msg = client.messages.create(model=CFG["claude_model"], max_tokens=1200,
                                 messages=[{"role": "user", "content": prompt}])
    raw = msg.content[0].text
    return json.loads(raw[raw.find("{"): raw.rfind("}") + 1])


def write_text(case):
    import anthropic
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
    facts = "\n".join("- " + f for f in case["facts"])
    text = _ask(client, PROMPT.format(
        court=case["court"], case_name=case["case_name"],
        outcome=case["outcome"], decided=case["decided"],
        facts=facts, source=case["source_url"]))
    if not text.get("court_case"):
        return text

    # Hook check: grade it, rewrite until it scores the target (max 3 rewrites)
    target = CFG.get("min_hook_score", 9)
    for _ in range(4):
        g = _ask(client, SCORE_PROMPT.format(
            target=target, facts=facts,
            current=json.dumps({"title": text["title"], "overlay": text["overlay"]})))
        text["hook_score"], text["hook_note"] = g["score"], g.get("why", "")
        if g["score"] >= target:
            break
        text["overlay"], text["title"] = g["overlay"], g["title"]
    return text


# ---------------------------------------------------------------- 2. image
def parse_markup(text):
    """Split '**bold** ***name*** __outcome__' into (word, style) tokens."""
    bold = italic = underline = False
    out = []
    prev_space = True
    for part in re.split(r"(\*\*\*|\*\*|__)", text):
        if part == "***":
            bold, italic = not bold, not italic
        elif part == "**":
            bold = not bold
        elif part == "__":
            underline = not underline
        else:
            if not part:
                continue
            for i, word in enumerate(part.split(" ")):
                if word == "":
                    continue
                # no space between this word and the previous one (e.g. "**2022**,")
                glue = i == 0 and not part.startswith(" ") and not prev_space and out
                style = ("bi" if (italic or underline) else "b" if bold else "r", underline)
                out.append((word, style, bool(glue)))
            prev_space = part.endswith(" ")
    return out


def fonts(size):
    f = CFG["fonts"]
    return {"r": ImageFont.truetype(f["regular"], size),
            "b": ImageFont.truetype(f["bold"], size),
            "bi": ImageFont.truetype(f["bold_italic"], size)}


def layout(tokens, size, max_w):
    fs = fonts(size)
    space = fs["r"].getlength(" ")
    lines, line, width = [], [], 0
    for word, (face, ul), glue in tokens:
        w = fs[face].getlength(word)
        add = w if (not line or glue) else space + w
        if line and not glue and width + add > max_w:
            lines.append((line, width))
            line, width, add = [], 0, w
        line.append((word, face, ul, glue, w))
        width += add
    if line:
        lines.append((line, width))
    return fs, space, lines


def render_image(overlay, photo_path, out_png):
    panel = CFG["text_panel_height"]
    max_w = W - 2 * CFG["side_margin"]
    img = Image.new("RGB", (W, H), "black")

    # bottom photo, cover-cropped
    if photo_path and Path(photo_path).exists():
        ph = Image.open(photo_path).convert("RGB")
        box_h = H - panel
        scale = max(W / ph.width, box_h / ph.height)
        ph = ph.resize((int(ph.width * scale) + 1, int(ph.height * scale) + 1))
        left = (ph.width - W) // 2
        top = max(0, (ph.height - box_h) // 3)  # keep faces high in frame
        img.paste(ph.crop((left, top, left + W, top + box_h)), (0, panel))

    tokens = parse_markup(overlay)
    # biggest font that fits the panel
    for size in range(CFG["max_font_size"], CFG["min_font_size"] - 1, -1):
        fs, space, lines = layout(tokens, size, max_w)
        line_h = int(size * 1.28)
        if len(lines) * line_h <= panel - 140:
            break

    d = ImageDraw.Draw(img)
    y = (panel - len(lines) * line_h) // 2
    for words, width in lines:
        x = (W - width) / 2
        for i, (word, face, ul, glue, w) in enumerate(words):
            if i and not glue:
                if ul and words[i - 1][2]:  # underline runs through the space
                    d.line((x, y + size * 1.12, x + space, y + size * 1.12), fill="white", width=3)
                x += space
            d.text((x, y), word, font=fs[face], fill="white")
            if ul:
                d.line((x, y + size * 1.12, x + w, y + size * 1.12), fill="white", width=3)
            x += w
        y += line_h
    img.save(out_png)


# ---------------------------------------------------------------- 3. video
def render_video(png, out_mp4):
    secs = str(CFG["video_seconds"])
    fade_start = str(max(0, CFG["video_seconds"] - 1.5))
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-loop", "1", "-i", str(png),
        "-stream_loop", "-1", "-i", str(ROOT / CFG["music_file"]),
        "-t", secs, "-r", "30",
        "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
        "-af", f"afade=t=out:st={fade_start}:d=1.5",
        "-c:a", "aac", "-b:a", "192k", "-shortest", str(out_mp4),
    ], check=True)


def build(case):
    DRAFTS.mkdir(exist_ok=True)
    png = DRAFTS / f"{case['id']}.png"
    mp4 = DRAFTS / f"{case['id']}.mp4"
    photo = case.get("image_used") or case.get("image") or ""
    render_image(case["text"]["overlay"], ROOT / photo if photo else None, png)
    render_video(png, mp4)
    return mp4


# ---------------------------------------------------------------- 4. upload
def video_url(mp4):
    """Public link to the video in this GitHub repo, pinned to the current commit
    so Make never gets an old cached copy."""
    repo = os.environ.get("GITHUB_REPOSITORY", "prk3252/truecrime-bot")
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    rel = Path(mp4).resolve().relative_to(ROOT.resolve()).as_posix()
    return f"https://raw.githubusercontent.com/{repo}/{sha}/{rel}"


def in_git(path):
    """True if this exact file is committed, so GitHub can serve it to Make."""
    rel = Path(path).resolve().relative_to(ROOT.resolve()).as_posix()
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT,
                             capture_output=True).returncode == 0
    clean = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", rel], cwd=ROOT).returncode == 0
    return tracked and clean


def upload_youtube(mp4, text, case_id):
    """Hands the video to the Make scenario, which uploads it to YouTube.
    Make's YouTube connection is a verified service, so uploads aren't locked private."""
    import urllib.request
    hook = os.environ["MAKE_WEBHOOK_URL"]
    text = add_hashtags(dict(text))  # in case the title was edited by hand
    payload = {
        "case_id": case_id,
        "video_url": video_url(mp4),
        "title": text["title"][:100],
        "description": text["description"],
        "privacy": CFG["privacy_status"],
    }
    req = urllib.request.Request(hook, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read().decode(errors="replace").strip()
    try:  # the scenario's Webhook response sends back {"video_id": "..."}
        vid = str(json.loads(body).get("video_id", "")).strip()
    except ValueError:
        vid = ""
    return "https://youtube.com/shorts/" + vid if vid else "sent to Make (" + body[:60] + ")"


# ---------------------------------------------------------------- commands
def cmd_draft():
    cases = load_cases()
    for c in cases:
        if c["status"] == "pending":
            probs = court_problems(c)
            if probs:
                c["status"], c["rejected_because"] = "rejected", "; ".join(probs)
                print(f"rejected {c['id']}: not a court case ({c['rejected_because']})")
                continue
            text = write_text(c)
            if not text.get("court_case"):
                c["status"] = "rejected"
                c["rejected_because"] = "Claude: " + text.get("reason", "not a court case")
                print(f"rejected {c['id']}: {c['rejected_because']}")
                continue
            from case_images import get_case_image
            DRAFTS.mkdir(exist_ok=True)
            photo, credit = get_case_image(c, ROOT, DRAFTS)
            c["image_used"] = str(Path(photo).relative_to(ROOT))
            if credit:  # Creative Commons licenses require this credit
                text["description"] += "\n\n" + credit
            c["text"] = add_hashtags(text)
            if text.get("hook_score", 10) < CFG.get("min_hook_score", 9):
                c["status"] = "needs_work"  # never posted until you fix it
                print(f"{c['id']}: hook only scored {text['hook_score']}/10, not posting")
                continue
            png = DRAFTS / f"{c['id']}.png"
            render_image(c["text"]["overlay"], ROOT / c["image_used"], png)
            c["status"] = "needs_canva"  # the Claude scheduled task turns it into a Canva video
            print(f"drew {c['id']}: {png} (waiting for the Canva video)")
    save_cases(cases)


def cmd_approve(case_id):
    cases = load_cases()
    for c in cases:
        if c["id"] == case_id:
            c["status"] = "approved"
    save_cases(cases)
    print("approved", case_id)


def cmd_render(case_id):
    c = next(c for c in load_cases() if c["id"] == case_id)
    print(build(c))


def cmd_picture():
    """For cases marked "needs_picture": find a freely licensed photo (or your own),
    draw the post picture, and hand it to the Canva step. Runs on GitHub, which can
    reach Wikimedia Commons."""
    from case_images import get_case_image
    cases = load_cases()
    for c in cases:
        if c.get("status") != "needs_picture":
            continue
        DRAFTS.mkdir(exist_ok=True)
        photo, credit = get_case_image(c, ROOT, DRAFTS)
        c["image_used"] = str(Path(photo).relative_to(ROOT))
        desc = c["text"]["description"]
        if credit and credit not in desc:
            tags = " ".join(MUST_TAGS + EXTRA_TAGS)
            desc = desc.replace("\n\n" + tags, "").rstrip() + "\n\n" + credit
            c["text"]["description"] = desc
            c["text"] = add_hashtags(c["text"])
        render_image(c["text"]["overlay"], ROOT / c["image_used"], DRAFTS / f"{c['id']}.png")
        c["status"] = "needs_canva"
        print(f"picture for {c['id']}: {c['image_used']} ({'credit added' if credit else 'no credit needed'})")
    save_cases(cases)


def cmd_fetch():
    """Downloads each Canva export (link saved by the Claude scheduled task) into drafts/ID.mp4.
    Canva's links expire after about 4 hours, so this runs right after the link is saved."""
    import urllib.request
    cases = load_cases()
    for c in cases:
        if c.get("status") != "exported" or not c.get("canva_export_url"):
            continue
        mp4 = DRAFTS / f"{c['id']}.mp4"
        try:
            with urllib.request.urlopen(c["canva_export_url"], timeout=120) as r:
                mp4.write_bytes(r.read())
        except Exception as e:
            print(f"{c['id']}: couldn't download the Canva video ({e}); it will be remade")
            c["status"], c["canva_export_url"] = "needs_canva", ""
            continue
        c.pop("canva_export_url", None)
        if c.get("approved_early"):
            c["status"] = "approved"
        else:
            c["status"] = "drafted" if CFG["require_approval"] else "approved"
        print(f"downloaded {c['id']}: {mp4} ({mp4.stat().st_size} bytes), status {c['status']}")
    save_cases(cases)


def cmd_post():
    cases = load_cases()
    nxt = next((c for c in cases if c["status"] == "approved"
                and not court_problems(c)), None)
    if not nxt:
        print("Nothing approved to post. Queue is empty.")
        return
    mp4 = DRAFTS / f"{nxt['id']}.mp4"
    if not mp4.exists() or not in_git(mp4):
        print(f"{nxt['id']}: video isn't committed to the repo yet, so Make can't fetch it. "
              "Commit drafts/ and run again.")
        return
    nxt["url"] = upload_youtube(mp4, nxt["text"], nxt["id"])
    nxt["status"] = "posted"
    save_cases(cases)
    print("posted", nxt["id"], nxt["url"])


if __name__ == "__main__":
    cmd, *args = sys.argv[1:] or ["help"]
    {"draft": cmd_draft, "picture": cmd_picture, "fetch": cmd_fetch, "post": cmd_post,
     "approve": lambda: cmd_approve(args[0]),
     "render": lambda: cmd_render(args[0])}.get(cmd, lambda: print(__doc__))()
