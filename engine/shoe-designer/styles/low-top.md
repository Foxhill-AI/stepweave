# Low-top lace-up

Read this with `SKILL.md` when the shoe is a low-top. The seven stages, the gates, the content rule, the checks and the stop rule are the same. Where this file differs from `SKILL.md`, this file wins for a low-top.

Men's is Printful product 578. Women's is 579.

## Print files

A low-top has two print files per shoe, so a pair is four files. Each is a 2250 × 2250 px square at 150 DPI.

| File | API placement | Pieces inside it | Board tab |
| --- | --- | --- | --- |
| Right quarters | `shoe_quarters_right` | outside quarter, inside quarter | Quarters |
| Right vamp and tongue | `shoe_tongue_right` | vamp, tongue | Vamp and tongue |
| Left quarters | `shoe_quarters_left` | outside quarter, inside quarter | Quarters |
| Left vamp and tongue | `shoe_tongue_left` | vamp, tongue | Vamp and tongue |
| Branding, only when asked | `label_inside` | one 1050 × 600 px label | none |

The quarters file is the shoe's main file. Lettering, the critique loop, the score, and the AI runs work on it. The vamp and tongue file is edited on its own board tab and saved beside it.

Guides are in `templates/low-top/mens/` and `templates/low-top/womens/`. Green on the guide is a piece. The black dotted line is the safe area. Thin solid lines across a piece are stitch lines: they are guide marks, not gaps in the print, so art prints across them. The tongue piece has no dotted line. Its safe area is an 8 mm margin this skill adds.

The branding file is the same for both shoes. Printful puts it on the insole, inside the tongue, and on the box lid. It is not on the outside of the shoe and not on the heel. Add it only when the customer asks for a name or logo inside the shoe.

## How the pieces sit on the shoe

- **Quarters.** Both pieces are upright: art that is upright in the print file is upright on the shoe, and the sole is at the bottom of each piece. The guide labels the upper piece OUTSIDE and the lower piece INSIDE, so no seam approval is needed. On the right shoe, the outside piece has the heel at its left end and the laces at its right end. The inside piece has the heel at its right end. The two meet at the heel seam: the left end of the outside piece joins the right end of the inside piece.
- **What is hidden on a quarter.** The sole covers the bottom of each piece, and the vamp covers the lower front: from about halfway along, the visible quarter narrows to a band under the laces. The measuring guide marks that edge. Only the safe area is sure to show. Keep subjects and words inside it.
- **Vamp.** "Up" in the print file points at the toe. Art reads upright to the wearer looking down, and upside down to someone facing the shoe. Turn a picture 180 degrees when it should read from the front.
- **Tongue.** "Up" also points at the toe. The laces cover the tongue down to about 70% of its height, and the eyelet rows cover its sides. Only the middle of the ankle end shows.
- **Left shoe.** Its guides are the mirror of the right shoe's. Mirror the art, and draw words and logos again so they read.

## Tongue logo

The tongue carries a logo by default. `start_scene.py` puts a `logo-tongue` layer in the visible part of the tongue, turned 180 degrees so it reads from the front. It uses the customer's logo file when the design has one, and the "StepWeave" wordmark when it does not.

The customer can remove it. Ask once, when showing the first tongue: "The tongue carries the logo. Keep it, change it, or take it off?" To take it off, use **Remove logo** on the board's Vamp and tongue tab, or delete the `logo-tongue` layer from the tongue scene. A removed logo does not come back by itself. **+ Logo → Tongue** puts it back.

Other logo spots: the vamp (`logo-front`) and the outside quarter (`logo-outside`). Each stays inside its safe area.

## Stages that differ

**2. Concepts.** Follow [../lace-up-prompt-checklist.md](../lace-up-prompt-checklist.md); the prompt gate applies to a low-top too. Describe the shoe in words: a low-top lace-up of the chosen cut, with black or white laces and sole to match the brief, seen from a three-quarter front angle so the front shows.

**3. Panels and 4. Build: pattern-first.** A low-top is not a painted scene. Its front and two sides are separate pieces that meet at stitched seams, and three painted backgrounds never agreed there. So every piece carries one ground, which is the shoe's design, and up to three pieces may carry a small accent on top of it:

```bash
python .cursor/skills/shoe-designer/scripts/run_design.py --slug <slug> --ground "<a quiet all-over pattern in words, or one color with its hex value>" [--subject "<one thing for the outside>"] [--inside-subject "<one for the inside>"] [--front-subject "<one for the front>"]
```

- **The ground is the design.** Ask for small things from the customer's story scattered evenly over one color (`deep navy with small scattered raindrops and tiny magenta sparks`). It is one picture, laid at one scale on all four pieces, so the seams always match. One flat color (give its hex value, `deep navy #141C3A`) is allowed and reads as bare. A ground with no accent at all is a whole shoe.
- **The accents are optional and small.** Each is one thing, cut out and placed for you: as large as the side's safe area allows, wholly inside it, at its bottom by the sole, facing the toe. That comes out toward the heel. A wide row of things came out smaller than one thing did. The prompt asks for the accent in colors that stand out from the ground. The front's accent is held to half the front's safe area and reads from above only; from the sides it looked like a drip or a patch, so leave it out unless the customer asks.
- **The tongue** carries the ground and the logo.
- **A uniform shoe: the logo as the accent.** A business wants a solid or neutral ground and its logo standing out, which is what a low-top does best. Give the one word `logo` as an accent (`--subject logo --inside-subject logo`) and the customer's own logo file goes there as it is, never redrawn, as large as the side allows with room round it, and upright on both shoes. It needs no concept, and a flat ground with only logo accents needs no picture at all. The build warns when the logo is close in brightness to its ground, and when it is fine line work that will read faint: say either to the customer and offer a darker or lighter ground, or a bolder version of the logo. Small lettering inside a logo is not readable at this size.
- The prompts are refused without `--ground`, no toe is asked for, and no reading of the concept is needed. Write the concept prompts in this style (a low-top printed all over with the pattern, with one small thing near the heel on each side), so the concept the customer picks is the shoe they get.
- **Say it at intake:** a low-top is a patterned shoe with small accents, not a scene with a hero figure. For a scene, offer a slip-on or a high-top.
- What the test builds showed: every seam clean on all of them; the two built this way, with a scattered ground and one accent a side, were both good enough to show. An accent comes out about a third of the side's height, a quarter to two fifths of the way along from the heel. A dark accent on a dark ground, or a thin one, reads weakly. See `task-list.md`, item 6a.

**The older way, a painted scene on a low-top,** is still in the scripts for designs that already have their backdrops. `run_design.py` builds it: backdrops for the outside, inside, vamp and tongue (the vamp and tongue turned 180 degrees), the quarters' front ends and the vamp's sides blended to one shared color, and a main subject on the vamp with `--subject-on vamp` (`--subject-picture` is a reference for drawing it). The subject is placed by its own outline, as large as the vamp's wedge-shaped safe area allows. When placing by hand:

- Each print file is its own coordinate space. A scene does not span the two files.
- Paint one backdrop per piece: `panel_paint.py fit --slug <slug> --panel outside|inside|vamp|tongue --image <file> --name <name>`. The vamp and the tongue usually take `--turn 180`. `panel_paint.py seams` is for the slip-on only.
- To carry a scene around the heel, make the outside piece's left end and the inside piece's right end the same color and the same horizon height.
- The vamp meets both quarters under a row of stitching. Keep what crosses that seam bold and simple, and match the colors on both sides.
- Lettering goes on the outside quarter. It runs level, along the bottom of the safe area, which is parallel to the sole. Keep it short enough for that stretch, about 80 mm. The vamp and tongue file has no sole edge, so it takes no lettering layer. Use a logo or a picture there.

**5. Photos.** Four files are hosted: both quarters and both vamp-and-tongue files, with blank files for a left shoe not designed yet.

**6. Refine.** How the seven checks read here:

- `outside-seam`: the outside quarter and the vamp agree in color and horizon where they meet.
- `inside-seam`: the inside quarter and the vamp agree where they meet, and the two quarters agree at the heel seam.
- `clear-of-seams`, `safe-zone`, `sole-curve`, `lettering-colors`, `concept-style`: as in `SKILL.md`. For `sole-curve`, the lettering is level with the sole.

**7. Finish.** Four final files: `<slug>_FINAL_R.png`, `<slug>_FINAL_L.png`, `<slug>_FINAL_R-tongue.png` and `<slug>_FINAL_L-tongue.png`, each 2250 × 2250 px.

## Not tested yet

- A physical sample. The placements above come from Printful's mockup photos (`docs/low-top-calibration/`).
- The AI critique run on a low-top. It reads the quarters file and was built on the slip-on.
