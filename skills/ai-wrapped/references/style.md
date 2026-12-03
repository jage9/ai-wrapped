# Style

The house look every deck shares. The template draws all of it and you can't change it; these guidelines are what you
need to write copy that fits the card. Art guidance lives in `art.md`, wording in `voice.md`.

## How a card shows your words

- **One hero, one idea.** Each card has exactly one hero: a big number, a chart, a list or one object picture. If the
  point needs a second number, it goes in the `sub` or `note`, never as a second hero.
- **Reveal order:** title or kicker, then the hero, then the sub, each on its own beat. Write so that order works: the
  title sets up, the hero lands, the sub pays off.
- **Numbers in the sub are bold and tinted** automatically, so a sub with one number reads stronger than one with three.
- **Number forms:** short numbers in full with separators (`18,402`), big ones abbreviated (`31.7B`, `2.4M`). Copy uses
  the same form as the card.
- **The film shows only what the still shows.** Anything worth seeing must be on the card, and line breaks you set
  with `\n` hold in both. Big moments land through movement, never light: don't ask for glows, flashes or pulses.
- **Partial months** get an asterisk from the template (`Dec*`); you add only a quiet word in the copy.

## Reference (fixed by the template)

You don't need this to write a deck; it's here so you can answer "why does it look like that?".

**Card:** 9:16, 540×960 rendered at 2× (1080×1920). Top to bottom: a fixed header (tool chips + "<Name>'s AI
Wrapped"), kicker or title, hero, unit (1–4 words, tinted), sub, grey fine print, a progress bar.

**Colour:** a near-black ground (`#141414`) with film grain; a slow shader aura fills the edges and leaves the middle
dark for text. Each card has a palette (`thermal`, `violet`, `ember`, `infrared`, `indigo`, `blaze`, `mint`; the money
card is `mint`) and one tint for title, hero, unit and bold numbers: lime `#CDEB6E`, lavender `#B9AEFF`, pink
`#FF9AD5`, coral `#FF8A7A`, amber `#FFD36B`, mint `#8FF0A8`; off-white `#F2EFE8` for body text and the cover, whew and
summary. Neighbouring cards never share a palette. Tools have fixed colours wherever they're compared (Claude orange
`#FF8A50`, Codex violet `#A99BFF`, others from `assets/palettes.json`) and appear as text chips, never logos.

**Type:** Archivo throughout. Titles and hero numbers weight 800–900 at 125% width with tight tracking; hero numbers in
tabular figures at 11–24% of the card width depending on length; sub and body weight 400 at about 3.8% of the width;
caps labels small, tracked out, 75% opacity.

**Art on the card:** every picture is recoloured through the card's palette; list rows rotate `thermal`, `violet`,
`ember`, `infrared`. Lists sit in rounded squares; hero objects float free with a soft halo.

**Motion:** the film is fixed (`render.md`, `motion.md`).
