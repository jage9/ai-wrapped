# AI Wrapped: motion spec (the film)

> **Making a deck?** Read §1 Principles and §2's length budget; they explain what the film will do with your lineup and copy.
> The rest is for template developers. Nothing here is tuned per user.

This is the single source of truth for how the Wrapped video moves. Every rule here is implemented in `SKILL/assets/template.html` under `?film` and rendered by `SKILL/scripts/render.mjs`, so every user gets the same film: only the data, the copy and the art change from person to person. **Motion constants are not per-user choices.** Don't retime, restyle or "enhance" a card for one person; if something looks wrong, fix the copy or the lineup instead.

## 1. Principles
1. **Only time is designed, and only the final stills appear.** The film uses the exact approved slides: same layouts, palettes, art and copy. Motion never adds new graphics, text or colours, and no data the final stills don't show. The deck's own build-up screens that aren't on a still are hidden in film (`display:none`): tally's "Good job" hours screen and on_repeat's "Your top words". Lead-in titles such as "You prompted a lot this year" and "N projects kept you company" stay. No hero showcases: the project names are made up, and a per-item hold only adds length. Things form first and hold still before anything is picked out of them.
2. **One beat grid.** Everything lands on the music: slide lengths, entrances, numbers landing and cuts.
3. **One language everywhere.** The same entrance, number roll, camera move and exit on every slide, so every slide feels like part of one film. Signature moments are rare: one shake in the whole film.
4. **Deterministic.** Frame N is identical on every run and every machine. No wall-clock time anywhere.
5. **Nothing glows and stops.** Big moments land through movement (a meter rolling, a word growing, a tile flying), never a brightness pulse or a light flash. Owner feedback, round 2: glow hits look cheap.
6. **Readable first.** The shader's centre stays calm (`safe`), text never sits on a moving bright band, and nothing moves while you're meant to read it except the slow camera push.

## 2. Tempo
- `?film&bpm=B`, where `BEAT = 60000 / B` ms. The default is 120 BPM. Set B to the track's measured tempo.
- Film time 0 = the first `go(0)` = the track's first downbeat. The renderer trims the audio with `--aoff` so they coincide.
- **Slide length `len`** is in beats and is always a multiple of 4, so every cut lands on a downbeat.
- **Beat times `at`** (in beats, halves allowed) replace each slide's `beats` array one for one, so `at[n]` is when `data-in=n` appears. They may be out of order. A mismatch in count is logged as an error.
- **Numbers** roll for exactly 2 beats, so a number started on beat n lands on beat n + 2.
- The spec table is `FILMSPEC` in `template.html`. Cards without an entry get a default spec (below).
- **Length budget: 60–100 s.** The recommended cut of about 17 cards lands in it. Over 100 s, light cards (≤ 3 beats) drop from 12 to 8 beats first; if it is still long, the user picked a long deck and the film simply runs longer (`FILM_LONG`): offer to drop a card, never drop one on your own. Never speed up the motion. Under 60 s (a thin deck) is allowed, with a `FILM_SHORT` warning; never pad beats.

| Slide | len | at (beats) |
|---|---|---|
| cover | 12 | 5, 0, 8 (the year at 0, the title at 5) |
| tally | 12 | 0, 1, 4, 4 (the hours screen is hidden) |
| arc | 12 | 0, 1, 6 |
| tokens | 12 | 0, 4, 6, 8 |
| api_cost | 12 | 0, 3, 6, 8 (the bill lands on 2, the notes on 3) |
| prime_time | 12 | 0, 2, 4, 7 |
| streak | 12 | 0, 1, 7 |
| projects (wall, n > 5) | 12 | 0, 0, 6, 6, 6, 6, 6, 6 (the wall forms by 1.5, others dim at 2.5, the top 5 blink 3–5, fly into the list at 6) |
| projects (n ≤ 5) | 8–12 | list: header 0, then one row per beat; no wall |
| moonlighting | 8 | 0, 1, 2, 3, 4, 5 |
| github | 12 | 0, 1, 6 |
| on_repeat | 12 | header 0, then one hit per beat (top hits only; the top words are hidden) |
| voice | 8 | 0, 1, 4 |
| complicated | 8 | 0, 2, 5 |
| swear_curve | 12 | 0, 1, 4, 4.5, 5, 5.5, 8 |
| archetype | 12 | 0, 4, 6, 8 (the one shake, on beat 1's reveal) |
| whew | 8 | 0, 3 |
| summary | 16 | 0, then a fade to black over the last 1.5 s |
| any other list card | 8 / 12 / 16 by rows | header 0, then one row per beat |

**Default spec** (any card not in the table, wildcards included): `len` = 8 if the card has ≤ 3 beats, else 12, growing by 4 until the last beat sits at or before `len − 4`. `at[0] = 0`; every next beat comes 2 beats later, or 3 when an object follows a number (so the number has landed). The deck logs `FILMSPEC_MISMATCH` if a spec's `at` count differs from the card's beats, and `render.mjs` stops with exit 5.

## 3. Global motion language (every slide)
- **Camera:** each slide pushes in from scale 1.00 to 1.035, linearly, across its whole length. Whew pushes to 1.08, the long exhale.
- **Entrance (`[data-in]`):** rises 4cqw from 0.97 scale and 1cqw blur. Opacity takes .35 s, transform .6 s on `--ease`, blur .45 s. It's crisper than the deck's ghost fade.
- **Headlines (`.x[data-in]`)** rise from behind a mask: `clip-path` opens from the bottom while the line travels up 45%, .6 s on `--ease`. No blur, no fade.
- **Numbers (odometer):** every `data.ct` is rebuilt as one column per digit. Each column is a strip 0→9 that rolls up to its digit behind a soft top/bottom mask. The leftmost digit rolls straight to its value, the second goes round once more, and every digit after that twice. All columns share one 2-beat duration and easing (`cubic-bezier(.3,.1,.1,1)`), so they land together on the beat. Commas, dots and B/M/K stay still. When it lands, the number becomes plain text again, identical to the still. No pulse, no glow.
- **Stacks** (one line replacing another): the old line clears in .2 s and the new one waits .12 s, so they never overlap.
- **Exit:** half a beat before the cut the whole slide pushes past the lens: scale 1.07, 1.4cqw blur, fade out over .3–.45 s, accelerating. The background carries the cut.
- **Anchors:** the header (logos and name) and the progress bar never animate. The bar fills linearly over each slide.
- **Start and end:** the film opens from black (a .9 s fade) and ends with a 1.4 s fade to black.

## 4. Background transitions (WebGL shader)
- **Only a crossfade.** The palette and shapes of one slide fade smoothly into the next. No ripple, no growing circle, no lit edge (owner feedback, round 2: the morph and bloom cuts felt jittery).
- In film mode the mix happens in linear light (`sqrt(mix(a², b², m))`), so two colours never pass through a muddy dark middle. The curve is smootherstep and lasts **2.5 beats**.
- It **starts with the exit**, half a beat before the cut, so the colour change straddles the cut: the old content leaves over the new palette and the new content enters into it.
- **Deck mode** keeps the original 1.1 s plain crossfade, so stills and the interactive deck are unchanged.
- Shader time comes from the page clock, which the renderer controls. Seeds follow slide order. Grain re-seeds at 12 Hz of film time.

## 5. Per-component choreography (applies to any card built from these pieces)
| Component | Motion |
|---|---|
| `big_number` | The odometer roll (§3), 2 beats, landing on the beat. Nothing happens after it lands. |
| `ranked_list` | Header first, then one row per beat (eighth notes for fast lists). Each row uses the standard entrance. |
| `curve` (hour curve, swear curve) | The line draws itself with `stroke-dashoffset` over 1.2–2.2 s. The peak dot or label pops on a spring after the line arrives. |
| `bars` (month bars) | Bars grow one per eighth note, left to right. Event markers ("switched sides") pop on a spring (scale 1.4 → 1), with no brightness. |
| `dot_grid` (streak) | Dots spring in quickly in order, like a chain reaction. A "live" dot blinks only after all the dots are in. |
| `github grid` | Cells pop column by column (left to right, spring from 0.2). Today's ring pulses on the beat. Future days stay as dashed outlines. |
| `object` (dreamy art) | Fades in with the standard entrance, then has one idle loop tied to its meaning. The flag waves (±3°, 2 beats). The flame ignites (spring from 0) then breathes on the beat. The fist bump punches in with its title. |
| `waveform` | The bars pump at one beat per stroke. |
| `swear list` | A tint-coloured censor bar wipes across each bleeped word as it lands (.6 s). |
| `summary card` | The card rises on a spring. The rows fill in 0.1 s apart (projects and hits from .45 s, stats from 1.05 s). The portrait glows once at 1.6 s and the website lands last at 1.9 s. |
| `cover` | It opens from black. On beat 0 the ribbon swells up from the bottom edge: it rises 35%, scaleY .5 → 1 from the bottom, its blur clears, 3 s ease-out-expo. the year mark grows up out of it: the whole word goes from scale .92 and blurred to sharp from .5 s, while each digit rises 55% on its own, .12 s apart. Its glow layers fade in last (from 1.6 s, over 2.6 s), so the glow *blooms* rather than flashes. The title rises in on beat 5. |
| `wall → top list` (projects) | Uses the still's own wall of n covers (4 columns, `ceil(n/4)` rows); there is no separate film field. Only when n > 5; with 5 or fewer the list lands directly. **Beats 0–1.5:** the title rises and the covers appear in a quick diagonal cascade (each fades in from scale .9, .07 s apart along the diagonal). **Beats 1.5–2.5:** the full wall holds, nothing moves except the slow camera push. **Beat 2.5:** the covers outside the top k = min(5, n) dim to 20% and go grey. **Beats 3–5:** each top-5 cover blinks once (two quick dips to 15% opacity, 380 ms), in rank order, half a beat apart. No travel, no zoom, no glow. **Beat 6:** the title and wall fade; the five lit covers fly straight into their rows' art (FLIP, 1.6 beats, rows .12 beat apart), then the numbers and names slide in and the header rises. 12 beats. |

**Accents:** one camera shake (.32 s, at most 1.1cqw) on the archetype punch. There are no light flashes anywhere.

## 6. Rendering
- `node SKILL/scripts/render.mjs WORK/out/wrapped.html WORK/out --video [--bpm B] [--audio track.mp3 --aoff S] [--limit ms]`
- It renders 1080×1920 at 30 fps: `wrapped.mp4` (H.264 `-crf 18 -maxrate 16M`, yuv420p TV range, faststart, AAC 192k faded out over the last 1.6 s when a track is given) and `wrapped-share.mp4` (crf 24, for phones and chat apps). Music only with the user's own file and their OK; the skill never downloads a track.
- `--check` loads `?film` and prints the plan (length, per-card spec, warnings); it exits 5 on a spec mismatch. Run it before a long render.
- It waits for `window.__wrapped.t0` (set by the first `go(0)`, after the embedded font is ready) before stepping; if the page never starts, it fails with the page's console errors.
- Playwright's fake clock drives timers, rAF and `performance.now`. Every Web Animation is paused and stepped by hand each frame (`__step`).
- **The clock must step in whole milliseconds that sum exactly** (`round((i+1)·dt) − round(i·dt)`). `runFor(33.333)` rounds up to 34 ms and drifts 2% ahead of the frames, which breaks music sync.
- `--shots t1,t2,…` saves PNG frames at exact film times. Use it to make transition contact sheets (−400, −150, +100, +350, +600, +900, +1300 ms around each cut) before rendering the full film.
- **No WebGL** (some remote boxes and containers, or `?nogl`): the background falls back to layered CSS radial gradients in each card's palette that crossfade over the same 2.5 beats. Neighbouring cards never share a palette, so every cut still changes colour.

## 7. Checks before shipping a film
1. Without `?film`, the deck and stills are unchanged.
2. Transition sheets: no frame where text overlaps text, no collapsed layout, no stray element.
3. Sync: the year's rise, the first number landing and the archetype punch fall on audible downbeats.
4. Watch it on a phone before posting.

## 8. Gotchas found while building
- **Specificity:** the film's general entrance rules use `:where(html.film)`. A higher-specificity rule overrode components that set their own transform: the year mark slid off-centre and every element kept a blur.
- **The shake:** it moves `#slides`, which must be `position:absolute; inset:0` in film mode. A transformed box becomes the containing block for its absolute children, and with no height the slides collapsed.
- **Blinking dots:** they must not animate before their grid is shown, or one dot appears early.
- **FLIP inside a pushed-in slide:** the slide is scaled by the camera push, so divide screen-space deltas by `rect.width / offsetWidth` before using them as a transform. Rows must have no entrance transform, or the art lands off target.
- **Odometer columns** are `height: 1lh`, top-aligned. That keeps the line box identical to plain text, so swapping back to text on landing doesn't move anything.
- **The film flag inside slide markup:** `S` is built before `const FILM` exists, so slide HTML that needs the flag must read `new URLSearchParams(location.search).has('film')` itself, or the page throws (TDZ) and the renderer never starts.
- **Class names:** film-only classes use their own prefixes (`pdim`, `ptop`, `pgo`, `hcap`). A generic name like `.hc` clashed with the hour curve's styles and made the hero's caption vanish.
