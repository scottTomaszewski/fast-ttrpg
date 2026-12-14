# Where the work stands (2026-12-13)

Delete or rewrite this file when the work below is done.

## What is going on
The owner ran the first table test (14 rounds, about 1 hour 15 minutes, the
owner and Pops playing all four heroes, no goblins). The notes are in
`docs/playtest-2026-12.md`. They ask for big changes. The owner and the
assistant are talking the design through, one question at a time. **Nothing
below is built yet.** No rule, number or rules page has changed since D4c.

The lab is built (`uv run fastcombat lab`, see `README.md` and the tuning
log, "The lab"). Use it to see what each change does: `--save before`, make
the change, `--compare before`.

## Decided by the owner so far (not yet built, not yet in the design doc)
- **Rounds:** keep many light rounds, 14 to 20. Do not shrink the fight.
- **Turns:** the shared steps (cards, resource, moving) stay all-at-once.
  Actions are taken one hero at a time. Initiative is optional.
- **Auto-attacks happen on their own**, in the shared phase, every round, on
  top of the hero's action. Leading option, the owner's. No auto while
  casting.
- **No cooldowns counted in rounds.** "Once a fight" or "once a rest" is
  fine.
- **Every class has a recover button**: free, not part of the rotation,
  gives resource back and does something fun. Shield Slam is the model.
  All the MMO resource patterns (builder and spender, refill, trade,
  channel, refunds) are welcome across future classes.
- **The Rogue** is the SWTOR Concealment Operative: melee burst, opens from
  hiding, builds and spends combo points, switches targets freely. Vanish
  is an escape, not her rotation. Vanish-in-and-out and DoT rogues are
  later classes. She should beat the Mage on one target.
- **Class goals** get written down as hard lines the simulator checks.
- **Taunt cards come off at the top of the party turn** (same moment as
  before, easier at the table).
- The owner likes one die plus a flat bonus more than many dice.

## Proposed by the assistant, not yet answered
- Auto comes after the shared move. Channels (Arcane Volley) keep the auto;
  casts do not.
- Loud: a Loud hit takes one Taunt card off; if the enemy then has none, it
  comes for you on its next turn; Loud is settled at the end of the party
  turn. (The owner played it this way; the wording is the assistant's.)
- Single-target abilities become one die plus a bonus (Backstab 1d6+4).
- Shield Slam's cooldown goes; Evocation and Ice Block become once a fight.
- The Rogue's recover button is a stim: energy back and a combo point.
- The class goals table (in the conversation; to go in the design doc):
  Rogue best on one enemy and loses nothing switching, weakest on groups;
  Mage best on groups, second on one enemy, control, hates moving; Guardian
  decides who gets hit, hardest to kill, saves allies; Druid heals ahead
  and has one catch-up; a later DoT rogue wins fights of 8 rounds or more
  on one enemy.
- Disrupt: no limit at all, it just costs your action. The lab shows the
  3-round cooldown never matters today (nothing moved with it at 0), and
  once a fight costs 8 points of wins in `stun_lock`.
- Sap is not broken by a boss's blast (blasts only hit heroes).

## Still to talk through (from the notes)
1. Table flow: optional initiative, what else to stop tracking.
2. The Rogue: finishers (Slice and Dice, Rupture, Kidney Shot, Cheap Shot,
   Garrote ideas), +1 combo point for breaking hiding, the opener and Sap,
   Backstab from hiding, auto-killing a last sapped enemy.
3. Survival: Regrowth is weak, the Druid and the Guardian each need an
   emergency button, too much grit, wiggle room for imperfect play (the lab:
   a sloppy party wins the Ogre fight 35% against 87%), and whether a
   healer is required.
4. The fight: damage Taunt cannot stop, more forced movement, Firebolt
   Loud or not, new tank ideas (a hook that roots, a "castling" swap).

## What the lab found first (500 fights a row, 2026-12-13)
- Rogue and Mage are tied on one target (7.2 and 7.0 a round on the dummy);
  the Mage does 9.0 against 3.8 on a pack.
- The Rogue cannot pay for anything on 38 to 40% of rounds on one target.
- The Guardian is under 30% HP for 20 to 41% of rounds in most fights.
- Heroes walk under one square a round in most fights.
- Without the Druid the party wins 10% or less almost everywhere (but that
  is three heroes in a fight sized for four).

## Older open items
See the tuning log, "Needs a decision". Most will be overtaken by the
changes above. The vault copies in `~/Documents/obsidian/main/fast-ttrpg/`
are from 2026-11-27; refresh them after the next change to `rules/`.
