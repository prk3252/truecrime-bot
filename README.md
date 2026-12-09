# True-crime Shorts bot

Every run, the bot:
1. Has Claude write the on-screen text for each new case, using only the facts you list.
2. Draws the post: black text panel on top (with bold, italic and underlined words) and your photo underneath.
3. Turns it into a 20-second vertical video with the same music track every time.
4. Uploads the next approved video to your YouTube channel as a Short.

GitHub runs it 5 times a day for free.

## One-time setup (about 30 minutes)

**1. Get the code onto GitHub**
Make a new **private** repo on github.com and upload everything in this folder.

**2. Add your music and photos**
- Put your song at `music/track.mp3`. It's the same track on every video.
- Put each case's photo in `images/`, for example `images/shirilla.jpg`.

**3. Get a Claude API key**
Go to console.anthropic.com, open API Keys and create a key. It's billed separately from your Claude subscription, and each post costs about a cent.

**4. Connect YouTube through Make**
The bot doesn't log in to YouTube itself. Videos uploaded by a home-made Google Cloud project are locked private until YouTube audits it, so a Make.com scenario does the upload instead.
1. At make.com, create a scenario with these modules in order:
   - **Webhooks > Custom webhook**: click Add, name it, and copy the webhook address.
   - **HTTP > Get a file**: URL = `video_url` from the webhook.
   - **YouTube > Upload a video**: connect your channel. Title = `title`, Description = `description`, Privacy = `privacy`, File = the file from the HTTP module, Made for kids = No.
   - **Webhooks > Webhook response**: Status 200, Body `{"video_id": "<the ID from the YouTube module>"}`.
2. Set the scenario to run immediately when data arrives, and turn it on.

**5. Add secrets on GitHub**
In your repo, open Settings, then Secrets and variables, then Actions, and click New repository secret. Add:
- `ANTHROPIC_API_KEY`: your key from step 3
- `MAKE_WEBHOOK_URL`: the webhook address from step 4

**6. Test it**
In the Actions tab, choose "Post 5x a day" and click **Run workflow**.

## Adding cases (your daily job)

Add entries to `cases.json`:

**Court cases only.** Every case must have a court, a case name, an outcome and a decision date. If one is missing, or Claude decides the facts don't describe a case decided in court, the bot marks the case `rejected`, writes the reason in `rejected_because`, and never posts it. Unsolved crimes, missing-person cases and open investigations are all rejected.

Allowed `outcome` values: `convicted`, `acquitted`, `sentenced`, `plea deal`, `mistrial`, `dismissed`, `civil verdict`, `appeal decided`.

```json
{
  "id": "short-unique-name",
  "court": "Cuyahoga County Court of Common Pleas, Ohio",
  "case_name": "State of Ohio v. Jane Doe",
  "outcome": "convicted",
  "decided": "2023-08-14",
  "image_search": "Cuyahoga County Justice Center Cleveland",
  "source_url": "link to a real news article",
  "facts": ["one verified fact per line", "dates, names, verdict, sentence"],
  "status": "pending"
}
```

**Pictures.** Each case gets a picture related to the case. The bot tries these in order:
1. **Your own photo:** add `"image": "images/name.jpg"` and put the file in `images/`. Only use photos you have the rights to.
2. **A photo of the courthouse** from Wikimedia Commons. The bot searches for `image_search`, or the court's name if you leave that out. It only uses freely licensed photos (CC0, public domain, CC BY, CC BY-SA), and it adds the photographer credit the license requires to the video description automatically. For better matches, set `image_search` to the courthouse building's name, like "Cuyahoga County Justice Center".
3. **A drawn case-file card** showing the case name, court, decision date and a red outcome stamp. Every case gets this if nothing else is found.

Then:
1. The next run drafts the case and saves the video in `drafts/`. Its status becomes `drafted`.
2. Watch the draft. If it's right, change `"status"` to `"approved"`.
3. The next run posts it. Each run posts one video, so 5 approved cases a day keeps the channel full.

If you don't want to review each draft, set `"require_approval": false` in `config.json`. Be careful with that: the video goes up with whatever Claude wrote, about real people.

To fix the wording by hand, edit `text.overlay` in `cases.json` and run `python bot.py render ID`.

Formatting codes in the text:
- `**bold**`
- `***bold italic***` (used for names)
- `__underlined bold italic__` (used for the verdict)

## Settings (config.json)
- `video_seconds`: length of each video
- `privacy_status`: `public`, `unlisted` or `private`
- `fonts`: to match Canva's look, download Open Sans from Google Fonts into `fonts/` and point these paths at the files

## Limits to know
- **Make limits:** each post uses a few Make operations. Check that your Make plan's monthly operations cover about 150 posts a month.
- **Music:** only use a track you have the rights to, such as one from YouTube Studio's Audio Library or one you bought a license for. A copyrighted song repeated on every video can get Content ID claims or strikes.
- **Photos:** news and court photos usually belong to TV stations. Reposting them can get your videos taken down.
- **Repetitive content:** YouTube doesn't pay out ad money for "mass-produced, repetitive" videos. Vary the cases and the writing.
