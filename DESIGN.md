# Dashboard design direction

Product: monitoring dashboard for crypto signal simulation.
Audience: the operator of the local strategy lab, checking what the scripts are analysing.
Direction chosen by the owner: dark trading desk.

## Dials

ENERGY 2, RHYTHM 2, MOTION 1. A monitoring tool should be calm and scannable. Motion is limited to hover and focus states, since movement does not help read numbers.

## Palette

- Base `#0E1214`, panels `#161D20`, hairlines `#263035`
- Primary text `#E6EDEA`, secondary text `#9BACA6`
- Signal green `#3FB27F`, signal red `#D9595B`, pending amber `#D9A441`

Neutral greys carry structure. The three colors carry one job only: signal state. That is why they are not used for decoration, buttons, or headings.

## Typography

- UI: system sans (`-apple-system`, `Segoe UI`, `Roboto`, sans-serif)
- Numbers: `ui-monospace`, `SFMono-Regular`, `Menlo`, monospace

Monospace is used only where digits need to align in columns. It is not used to imitate a terminal.

## Composition

One page. Header with product name, last refresh time, and simulation notice. Main column holds signal cards grouped by variant, with a real filter control for pair and variant. Side rail holds the leaderboard and recent runs. A data status section sits at the bottom. The hierarchy follows the operator's task: what is the signal now, then has any variant qualified, then is the data fresh.

## Assets

No logo, avatar, or illustration is generated. The product name is set as text. No invented statistics appear; every number comes from `site/data/data.json`.
