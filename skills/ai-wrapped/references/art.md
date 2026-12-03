# Art

You are an art director briefing a photographer: one object per idea. Some cards carry one square picture of a single
object, shot as a dreamlike long exposure on a dark ground. The deck recolours every picture with a gradient-map filter
in the card's palette (`thermal`, `violet`, `ember`, `infrared`, `indigo`, `blaze`, `mint`; luminance → palette ramp),
so the source colours don't matter. What matters is one clear subject, contrast, silhouette, glow and grain.

You write the briefs. `SKILL/scripts/gen_art.py` only runs them.

## Which keys get art

- **`proj-1` … `proj-5`**: the `projects` card (and the summary's thumbnails), one per codename.
- **`archetype`:** one object that *is* the persona, from its title and its habit (a night-shift lamp, a red pen for
  "Professional Second-Guesser"). The card uses it automatically; without it the card shows the house `fistbump`.
- **`whew`:** this person at the end of their year, from their top habit (a laptop asleep on a pile of takeout boxes,
  a desk lamp left on at dawn). Without it the card shows the bundled picture every deck shares.
- **`topic-1` …** for the `moonlighting` rows, and **any key a wildcard names** in its `art` field. Make these
  whenever art is on: they are the most personal pictures in the deck.
- **Everything else is fixed:** the cover band, `flag` / `die` / `heartbreak` (complicated), `taximeter` (tokens),
  `cash` (api_cost) and `flame` (streak) come from the bundled house objects. The palette
  per card is assigned by the template.

A key with no picture falls back to an abstract house tile, so never wait on art. Point `profile.json → art` at each
file you made (`{"proj-1": "art/proj-1.png"}`, paths relative to WORK).

## The ladder

Take the first rung that works. When some jobs fail, fill each missing key from a lower rung.

1. **Codex image generation**
   - `python3 SKILL/scripts/gen_art.py --check` must report `image_gen_ready: true` (a ChatGPT login; API-key logins
     can't generate images).
   - **Ask the user first** (the kickoff does). Each image uses roughly 3–5× the quota of a normal turn; a deck's worth
     can hit the daily image cap on Plus. Up to 3 run at a time, 240 s timeout each, one retry: a few minutes in all.
   - Only the prompt text (the frame plus your brief) goes to OpenAI, through the user's own Codex. No stats, names
     or files.
2. **Your own image tool**, when Codex is missing, not logged in with ChatGPT, or declined. Run
   `python3 SKILL/scripts/gen_art.py jobs.json --prompts` for the exact prompts, send each to your tool and save the
   result as `<out>/<key>.png`.
3. **The bundled library**, `SKILL/assets/art/` (`index.json` maps each key to `{file, kind, suggested_palette,
   fits}`). Use it when nothing else can draw, or for any key that failed. For project art these are generic stand-ins;
   never present them as made for the user.

## Running Codex

```bash
python3 SKILL/scripts/gen_art.py jobs.json WORK/art     # --timeout 240 --parallel 3 are the defaults
```

Before anything is sent, `gen_art.py` scans every brief against the private project words in `WORK/stats.json`
(`--work WORK` if it isn't the default) and refuses a brief that hits, without printing the word. Rewrite that brief.

`jobs.json`:

```json
[
  {"key": "proj-1", "brief": "a paper boat sailing across a sheet of graph paper"},
  {"key": "proj-2", "brief": "a tangle of headphone cables tied into a loose bow"},
  {"key": "topic-1", "brief": "a cast-iron pan with a single egg, steam curling up"}
]
```

- **`key`:** lowercase letters, digits, `-` and `_`; it names the output, `OUT_DIR/<key>.png`.
- **`frame`:** optional; defaults to `dreamlike`, the only house frame.

What the script does:

- It runs `codex exec --enable image_generation -s workspace-write --skip-git-repo-check -C <tmpdir> '$imagegen …' < /dev/null`,
  one temporary folder per job, stdin closed (Codex otherwise waits on it forever).
- It finds the image in this order: the PNG Codex saved in the job's tmpdir; a new PNG under
  `${CODEX_HOME:-~/.codex}/generated_images/` in the session folder named in that job's log; the only new PNG there,
  if exactly one appeared. If no image is clearly that job's, the job fails; it never guesses.
- Logs go to `OUT_DIR/logs/<key>.attempt<N>.log`. Stdout ends with
  `{"ok": [{key, file, source, seconds, attempts}], "failed": [{key, reason, logs}]}`; exit 0 only when every job worked.
- It never reads `auth.json` or any other Codex file; it only lists PNG names under `generated_images`.

When a job fails, read its log. A `timeout` usually means the image cap or a slow queue. Usage or rate-limit messages
mean the quota is spent: stop generating and use the library for the rest; don't loop.

## The frame

`FRAMES["dreamlike"]` in `SKILL/scripts/gen_art.py` is the source of truth. The prompt starts with the preamble
*"$imagegen Use your image generation tool to create ONE square image, then save it in the current directory as
`<key>.png` (copy the generated file here)."*, then:

> Image brief: {brief}, rendered as a dreamlike, ethereal photograph: the subject partly dissolves into soft blurred gradient light, long-exposure ghosting trails, heavy film grain, glowing edges, abstract and moody, single subject centred and clearly recognisable, plain dark background, high contrast between subject and background. No text, no letters, no logos, no numbers anywhere.

and ends: *"Reply only with the saved filename."* Don't add glossy, 3D, chrome or holographic styles; the cards moved
away from them.

## Writing briefs

Work from the codename, its hint and the aggregates in summary.md (habits, hours, months) only. A brief is the one
thing that leaves the machine, so it never draws on real project names, repo contents or anything from PRIVATE beyond
what the codename already says.

- **Turn the story into an object you can hold.** A billing dashboard: *"a pocket calculator wrapped in a ribbon of
  receipts"*. A CLI tool: *"a pocket knife with one tiny blade open"*. Fixing flaky tests: *"a house of cards with one
  card held by a paperclip"*.
- **One twist** that makes it this user's, then stop: a state (*half-built, frosted, tangled*), a companion (*a pigeon
  carrying …*) or a setting (*under a crescent moon*).
- **10–20 words**, object recognisable. The frame already handles light, grain and background; don't repeat style words.
- **Vary the subjects** across the deck: not three screens, not three robots.

What never goes in a brief, because it leaves the machine and the deck gets shared:

- text, logos, brands, readable UI, country flags;
- the user's name, company, repo, client, product or anyone else's name; faces or likenesses of real people;
- health, money amounts, employers, locations and relationships, even as metaphors the user didn't choose.

Before you send a job, check each brief: can someone picture it in one second? Is it free of text and names? Could the
user read it aloud without wincing? Any "no" means rewrite it.
