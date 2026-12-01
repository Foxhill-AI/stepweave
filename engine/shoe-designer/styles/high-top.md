# High-top lace-up

Read this with `SKILL.md` when the shoe is a high-top. The seven stages, the gates, the content rule, the checks and the stop rule are the same. Where this file differs from `SKILL.md`, this file wins for a high-top.

Men's is Printful product 513. Women's is 525.

## Print files

Two print files per shoe, so a pair is four files. Each is a 2250 × 2250 px square at 150 DPI.

| File | API placement | Pieces inside it | Board tab |
| --- | --- | --- | --- |
| Right quarters | `shoe_quarters_right` | outside quarter, inside quarter | Quarters |
| Right tongue | `shoe_tongue_right` | tongue | Tongue |
| Left quarters | `shoe_quarters_left` | outside quarter, inside quarter | Quarters |
| Left tongue | `shoe_tongue_left` | tongue | Tongue |
| Branding, only when asked | `label_inside` | one 1050 × 600 px label | none |

The quarters file is the shoe's main file: lettering, the checks, the score and the AI runs work on it. Each print file is its own coordinate space; a scene does not span the two. There is no vamp piece: each quarter runs from the heel to the rubber toe cap, so the two quarters are the whole side of the shoe.

Guides are in `templates/high-top/mens/` and `templates/high-top/womens/`. The scripts handle two oddities, so never place art by eye on a raw guide file: the quarters guide is larger than its print area and is cut to it, and the tongue guide has laces and eyelets drawn over it as guide marks (art prints under them). The tongue has no dotted line; its safe area is an 8 mm margin this skill adds.

The branding file is the same for both shoes. Printful puts it on the insole, inside the tongue, and on the box lid. Add it only when the customer asks for a name or logo inside the shoe.

## How the pieces sit on the shoe

- **Quarters.** Both pieces are upright, sole at the bottom. The guide labels the outside and the inside, so there is no seam to approve. On the right shoe the outside piece has the heel at its left end and the toe cap at its right end; the inside piece has the heel at its right end. They meet at the heel seam.
- **What is hidden.** The sole covers the bottom of each piece, the toe cap covers the front end, and the eyelet row and laces run along the front edge. The safe area's top edge slopes: full height at the heel, dropping toward the toe under the eyelets. A scene that reaches toward the toe goes under the laces, so keep the main subject toward the heel.
- **The visible part is wider than the piece.** The piece is about 5 wide to 3 tall, but what shows is about 2.1 wide to 1 tall, because the sole hides the bottom. Backdrops are asked for at the visible shape and placed whole, with the bottom on the foxing line. A heel subject such as a moon sits at least 15% below the top.
- **The toe** is the last fifth of the outside piece: a low wedge under the laces. The customer chooses what happens there (see `SKILL.md`).
- **The inside quarter.** The laces cover its left third and two vent eyelets sit low on the side (the notch in its safe area). It is the same place as the outside, in the same colors and brightness, with the largest thing the setting names toward the heel, about 68% across. Asked for "one bold centerpiece" in louder colors, the model invented a landmark the concept never had, and the two sides clashed at the heel. Its heel end carries the setting's own ground and sky to the edge: asked for a plain tenth, it came back as a flat wall of color.
- **A second key thing** (a balloon beside a hare): give it with `--feature "..."`. The outside prompt places it where the reading has it, and the inside and the tongue rule it out. Named only in the setting, it was dropped from the outside when that picture was asked for again, and turned up on the tongue and the inside.
- **The tongue.** "Up" in the print file points at the ankle, so art reads upright from the front. The laces cross it below about 12% of its height and the collar covers its sides: only the top middle shows clear, the rest shows in diamonds between the laces. Give it a calm color or simple pattern that agrees with both quarters.
- **The left shoe** is a true mirror of the right, with words and logos drawn again upright. A mirrored picture is mirrored all the way: a globe's continents and the direction of its light flip.

## The tongue logo and wording

The tongue carries a logo by default, at the top above the laces: the customer's logo file when the design has one, the "StepWeave" wordmark when it does not. Ask once, when showing the first tongue: "The tongue carries the logo. Keep it, change it, or take it off?" **Remove logo** on the board's Tongue tab takes it off; **+ Logo → Tongue** puts it back.

The window is small, about 39 mm wide and 37 mm tall. Wording too wide for one line is broken onto up to three lines and set as large as the window allows; `--tongue` at the start does this, picks the color from the text color template, and warns when letters come out under 4 mm.

- **Men's 513:** the collar clips wording that sits high. The build places it a third of its height lower. Check it on the outside photo.
- **Women's 525:** the wording stays at the top of the window; lower puts it under the top lace. Check the front photo for the sides of the word, which the flaps can cut. A logo that fills the window's width loses the ends of its name the same way (seen 2026-11-20 on a mark about 38 mm wide); a round or square mark stays whole.

The other spots are the outside quarter (`logo-outside`), which has much more room, and the inside quarter (`logo-inside`): toward the heel, clear of the laces and the two vent eyelets. A line of wording that will not fit beside the outside's subject at a readable size can go on the inside under its centerpiece.

## Stages that differ

**2. Concepts.** Follow [../lace-up-prompt-checklist.md](../lace-up-prompt-checklist.md); the prompt gate refuses a high-top's prompts until the measured review backs them. Describe the shoe in words: a high-top lace-up of the chosen cut, rubber toe cap, laces and sole to match the brief, seen from the outside.

**3. Panels.** The automatic prompts ask for the outside and inside backdrops at the visible shape, put the main interest toward the heel, carry the toe choice, and give the inside its centerpiece. A hand-written panel prompt must do the same, and the gate checks it.

**3. Panels, the inside centerpiece.** The model tends to paint it in the middle of the picture whatever the prompt says, which lands it on the vent eyelets. Have a helper read where it came back before building, and say so to the customer when it has to be moved.

**4. Build.** The outside's heel end and the inside's heel end are blended to one color so the scene runs around the heel. When figures stand near the heel end of the outside picture, rebuild with `--heel-band-mm 45`. Open `regions/*-inside.png` as well as the outside: check the centerpiece against the laces and the vent eyelets. Lettering goes on the outside quarter, level with the sole: along the bottom of the safe area (about 180 mm), or high near the heel, where two short lines read clearly. Lettering at the heel end wraps toward the seam.

**5. Photos.** Four files are hosted: both quarters and both tongues, with blank files for a left shoe not designed yet. Check the tongue wording as above, and the inside heel seam: a bright subject at the heel can show a sliver past it.

**6. Refine.** How the seven checks read here:

- `outside-seam`: the outside quarter and the tongue agree in color where the laces show the tongue.
- `inside-seam`: the inside quarter and the tongue agree, and the two quarters agree at the heel seam.
- `safe-zone`: nothing important sits on the vent eyelets. Supporting art (the edge of a canopy, a clump of trees) may run past the safe line toward the laces; say in the check's note what the laces cover. Pass such layers to `measure_checks.py --supporting a,b`.
- `sole-curve`: the lettering is level with the sole.

**7. Finish.** Four final files: `<slug>_FINAL_R.png`, `<slug>_FINAL_L.png`, `<slug>_FINAL_R-tongue.png` and `<slug>_FINAL_L-tongue.png`, each 2250 × 2250 px.

## Building by hand

`run_design.py` does all of this. The pieces, when one is needed: `start_scene.py --slug <slug> --iteration it001` writes a blank scene per print file with the tongue logo placed; `auto_scene.py prompts --slug <slug> --subject "..."` stages the panel prompts; `auto_scene.py build --slug <slug> --iteration <next> [--mirror yes] [--tongue-text "Words"] [--heel-band-mm 45]` builds; `panel_paint.py fit --slug <slug> --panel outside|inside|tongue --image <file> --name <name>` fits one backdrop. A blank `it001` already exists after the start, so build into the next iteration.

## Not tested yet

- A physical sample. The placements above come from Printful's mockup photos (`docs/high-top-calibration/`).
- The AI critique run on a high-top. It reads the quarters file and was built on the slip-on.
