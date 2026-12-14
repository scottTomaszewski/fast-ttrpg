"""The lab: many test fights, measured the same way, easy to compare.

One fight cannot say how the classes do in every kind of fight. So the lab
plays a whole set of them. Each lab fight is built to stress one thing: one
tough enemy, a pack, enemies that stun, damage nobody can dodge, and so on.
Lab fights are for measuring only. Nobody plays them at the table, and they
make no rules pages.

Where things live:

- `lab/fights/` holds the lab fights, one file each, in the same form as
  the fights in `game/fights/`.
- `lab/lab.toml` lists the scenarios (the rows of the table), the parties
  that play them, and how many fights to play.

A row is one scenario played by one party. Every row gets the same small
set of measures (see `MEASURES`). They are worked out from what happened
in the fights (damage done, HP lost, squares walked), never from an
ability's name, so they keep working when the rules change.

Each measure is a mean over the fights of a row. With it comes how sure
it is (its standard error), so two runs can be compared and only the
changes bigger than the luck of the dice are shown (see `compare`).

Shares are written as 0.25 for 25%.
"""

import json
import math
import os
import random
import time
import tomllib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from fastcombat.fight import FightResult, run_fight
from fastcombat.numbers import NumbersError, load_fight, load_numbers
from fastcombat.policies import Sloppy, default_policy
from fastcombat.units import new_state

ROOT = Path(__file__).resolve().parents[2]
LAB = ROOT / "lab"
OUT = ROOT / "out" / "lab"


@dataclass(frozen=True)
class Measure:
    """One number in the table: its key, its column title, and how to print it.

    `share` measures are printed as whole percents, the others with one
    decimal. A measure with `by_hero` has one value for each hero; its key
    in the results is then like "dmg:mage".
    """

    key: str
    title: str
    share: bool
    by_hero: bool
    what: str


# The fixed set. Change it with care: saved runs are compared by these keys.
MEASURES = (
    Measure("win", "win", True, False, "share of fights the party won"),
    Measure("rounds", "rounds", False, False, "how many rounds a fight lasted"),
    Measure("hp_left", "HP left", True, False,
            "the party's HP at the end, as a share of full (0 when everyone fell)"),
    Measure("heal", "heal/rd", False, False, "HP healed each round, the whole party"),
    Measure("wasted", "wasted", True, False, "share of all healing that went past full HP"),
    Measure("foes_out", "foes out", True, False,
            "share of enemy turns lost to a stun, a sap or a sheep"),
    Measure("stunned", "stunned", True, False, "share of hero turns lost to a stun"),
    Measure("dmg", "damage a round", False, True, "damage the hero did each round"),
    Measure("taken", "HP lost a round", False, True, "HP the hero lost each round"),
    Measure("low", "rounds under {low} HP", True, True,
            "share of rounds the hero ended up, but under the low-HP line"),
    Measure("downs", "times down a fight", False, True, "times the hero went down in a fight"),
    Measure("moved", "squares walked a round", False, True,
            "squares the hero walked each round they were up"),
    Measure("broke", "rounds too poor to act", True, True,
            "share of rounds the hero could not pay for any ability"),
)
_BY_KEY = {m.key: m for m in MEASURES}


@dataclass(frozen=True)
class Party:
    """A party in the lab: its heroes, and how often they make mistakes."""

    name: str
    heroes: tuple[str, ...]
    sloppy: float = 0.0  # share of act steps a hero just auto-attacks (see `policies.Sloppy`)


@dataclass(frozen=True)
class Scenario:
    """One lab fight: its name, what it stresses, its file, and who plays it."""

    name: str
    stresses: str
    fight: Path
    parties: tuple[str, ...]


@dataclass(frozen=True)
class LabConfig:
    """Everything in `lab/lab.toml`."""

    fights: int  # fights played for each row
    seed: int  # the first seed; every row plays the same seeds
    low_hp: float  # a hero under this share of max HP is "low"
    main_party: str  # the party the per-hero tables are about
    sigmas: float  # compare: a change must be this many standard errors...
    min_share: float  # ...and at least this big for a share...
    min_number: float  # ...or this big for any other number
    parties: dict[str, Party]
    every_scenario: tuple[str, ...]  # the parties that play a scenario with no list of its own
    scenarios: list[Scenario]


def load_lab(path: Path) -> LabConfig:
    """Read and check the lab file. A mistake stops with a message saying where."""
    with open(path, "rb") as file:
        try:
            raw = tomllib.load(file)
        except tomllib.TOMLDecodeError as error:
            raise NumbersError(f"{path}: this is not a TOML file ({error})") from error
    try:
        parties = {
            name: Party(name, tuple(table["heroes"]), float(table.get("sloppy", 0.0)))
            for name, table in raw["parties"].items()
        }
        every = tuple(raw["every_scenario"])
        scenarios = []
        for name, table in raw["scenarios"].items():
            fight = ROOT / table["fight"] if "fight" in table else path.parent / "fights" / f"{name}.toml"
            scenarios.append(
                Scenario(name, table["stresses"], fight, tuple(table.get("parties", every)))
            )
        config = LabConfig(
            fights=raw["fights"],
            seed=raw["seed"],
            low_hp=raw["low_hp"],
            main_party=raw["main_party"],
            sigmas=raw["compare"]["sigmas"],
            min_share=raw["compare"]["min_share"],
            min_number=raw["compare"]["min_number"],
            parties=parties,
            every_scenario=every,
            scenarios=scenarios,
        )
    except KeyError as missing:
        raise NumbersError(f"{path}: {missing} is missing, and it has to be there") from None
    for scenario in config.scenarios:
        if not scenario.fight.is_file():
            raise NumbersError(f"{path}: scenarios.{scenario.name}: there is no file {scenario.fight}")
        for party in scenario.parties:
            if party not in parties:
                raise NumbersError(f"{path}: scenarios.{scenario.name}: there is no party {party!r}")
    if config.main_party not in parties:
        raise NumbersError(f"{path}: main_party: there is no party {config.main_party!r}")
    return config


# --- Playing ------------------------------------------------------------------


def play_row(
    numbers_path: Path,
    overrides: dict[str, object],
    fight_path: Path,
    party: Party,
    seeds: range,
) -> list[FightResult]:
    """Play one row: one scenario, one party, every seed.

    Each hero plays their class's normal rules. In a sloppy party each
    hero is wrapped in `Sloppy`. The mistakes are rolled from the seed and
    the hero's name, apart from the fight's own dice.
    """
    numbers = load_numbers(numbers_path, overrides)
    fight = load_fight(fight_path)
    heroes = list(party.heroes)
    ids = {hero.id: hero.cls for hero in new_state(numbers, fight, heroes, 0).heroes.values()}
    results = []
    for seed in seeds:
        policies = {}
        for hero_id, cls in ids.items():
            policy = default_policy(cls)
            if party.sloppy > 0:
                policy = Sloppy(policy, party.sloppy, random.Random(f"{seed}:{hero_id}"))
            policies[hero_id] = policy
        results.append(run_fight(numbers, fight, heroes, policies, seed=seed))
    return results


def measure(results: list[FightResult], low_hp: float) -> dict[str, list[float]]:
    """Every measure for one row, as `[mean, standard error]` by key.

    Each fight gives one value for each measure, and the row's number is
    the mean of those. A measure a fight cannot give (the wasted share of
    healing, in a fight with no healing) is left out of the mean. A measure
    no fight can give is left out of the row.
    """
    values: dict[str, list[float]] = {}

    def note(key: str, value: float | None) -> None:
        if value is not None:
            values.setdefault(key, []).append(value)

    for r in results:
        t = r.tally
        heroes = list(t.damage)
        healed, over = sum(t.healing.values()), sum(t.overhealing.values())
        up_turns = sum(t.up_rounds.values())
        note("win", float(r.won))
        note("rounds", float(r.rounds))
        note("hp_left", r.hp_left)
        note("heal", healed / r.rounds)
        note("wasted", over / (healed + over) if healed + over else None)
        note("foes_out", t.enemy_turns_lost / t.enemy_turns if t.enemy_turns else None)
        note("stunned", sum(t.stunned_rounds.values()) / up_turns if up_turns else None)
        for h in heroes:
            up = t.up_rounds[h]
            low = sum(1 for share in t.hp_by_round[h] if 0 < share < low_hp)
            note(f"dmg:{h}", t.damage[h] / r.rounds)
            note(f"taken:{h}", t.damage_taken[h] / r.rounds)
            note(f"low:{h}", low / r.rounds)
            note(f"downs:{h}", float(t.times_down[h]))
            note(f"moved:{h}", t.squares_moved[h] / up if up else None)
            note(f"broke:{h}", t.starved_rounds[h] / up if up else None)
    return {key: _mean_and_error(v) for key, v in values.items()}


def _mean_and_error(values: list[float]) -> list[float]:
    """The mean, and its standard error: how far off the mean could be by luck."""
    n = len(values)
    mean = sum(values) / n
    if n < 2:
        return [mean, 0.0]
    spread = sum((v - mean) ** 2 for v in values) / (n - 1)
    return [mean, math.sqrt(spread / n)]


def _row(job: tuple) -> tuple[str, dict]:
    """Play and measure one row. On its own so it can run in another process."""
    key, numbers_path, overrides, fight_path, party, seeds, low_hp = job
    results = play_row(numbers_path, overrides, fight_path, party, seeds)
    return key, {
        "heroes": list(results[0].tally.damage),
        "measures": measure(results, low_hp),
    }


def run_lab(
    config: LabConfig,
    numbers_path: Path,
    overrides: dict[str, object] | None = None,
    only: list[str] | None = None,
    jobs: int = 1,
) -> dict:
    """Play every row of the lab and give back the results, ready to save.

    `only` keeps just the scenarios named. `jobs` is how many rows are
    played at the same time, each in its own process; the results are the
    same whatever it is.
    """
    seeds = range(config.seed, config.seed + config.fights)
    todo = []
    for scenario in config.scenarios:
        if only and scenario.name not in only:
            continue
        for name in scenario.parties:
            key = f"{scenario.name}/{name}"
            party = config.parties[name]
            todo.append(
                (key, numbers_path, overrides or {}, scenario.fight, party, seeds, config.low_hp)
            )
    if jobs > 1:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            rows = dict(pool.map(_row, todo))
    else:
        rows = dict(map(_row, todo))
    return {
        "fights": config.fights,
        "seed": config.seed,
        "low_hp": config.low_hp,
        "set": {key: value for key, value in (overrides or {}).items()},
        "rows": rows,
    }


# --- Printing -----------------------------------------------------------------


def format_lab(results: dict, config: LabConfig, show: str | None = None) -> str:
    """The results as a few small tables, scenarios down the side.

    First the fight itself for the main party. Then the win rate of every
    party. Then one block for each per-hero measure, two blocks side by
    side. `show` picks another party for the per-hero tables. A scenario
    with parties of its own (the dummy's duos) gets a line for each.
    """
    rows = results["rows"]
    main = show or config.main_party
    scenarios = [s for s in config.scenarios if any(k.startswith(f"{s.name}/") for k in rows)]
    wide = max(len(s.name) for s in scenarios) + 2
    out: list[str] = []

    fight = [m for m in MEASURES if not m.by_hero]
    out.append(f"The fight ({main})")
    out.append(f"{'':<{wide}}" + "".join(f"{m.title:>9}" for m in fight))
    for s in scenarios:
        row = rows.get(f"{s.name}/{main}")
        if row is not None:
            cells = "".join(f"{_cell(row, m.key, m):>9}" for m in fight)
            out.append(f"{s.name:<{wide}}{cells}")

    parties = [p for p in config.parties if any(f"{s.name}/{p}" in rows for s in scenarios)]
    width = max(9, *(len(p) + 2 for p in parties))
    out += ["", "Wins, by party"]
    out.append(f"{'':<{wide}}" + "".join(f"{p:>{width}}" for p in parties))
    for s in scenarios:
        cells = ""
        for p in parties:
            row = rows.get(f"{s.name}/{p}")
            cells += f"{_cell(row, 'win', _BY_KEY['win']) if row else '-':>{width}}"
        out.append(f"{s.name:<{wide}}{cells}")

    # The per-hero tables: the main party's row for each scenario, and a row
    # for each party that only this scenario has.
    shared = {main, *config.every_scenario}
    lines: list[tuple[str, dict]] = []
    for s in scenarios:
        if f"{s.name}/{main}" in rows:
            lines.append((s.name, rows[f"{s.name}/{main}"]))
        for p in s.parties:
            if p not in shared and f"{s.name}/{p}" in rows:
                lines.append((f"{s.name} ({p})", rows[f"{s.name}/{p}"]))
    heroes = list(dict.fromkeys(h for _, row in lines for h in row["heroes"]))
    wide = max(len(label) for label, _ in lines) + 2
    by_hero = [m for m in MEASURES if m.by_hero]
    low = f"{results['low_hp']:.0%}"
    for left, right in zip(by_hero[0::2], by_hero[1::2]):
        block = len(heroes) * 9
        out += ["", f"{'':<{wide}}{left.title.format(low=low):<{block + 3}}{right.title.format(low=low)}"]
        names = "".join(f"{h[:8]:>9}" for h in heroes)
        out.append(f"{'':<{wide}}{names}   {names}")
        for label, row in lines:
            a = "".join(f"{_cell(row, f'{left.key}:{h}', left):>9}" for h in heroes)
            b = "".join(f"{_cell(row, f'{right.key}:{h}', right):>9}" for h in heroes)
            out.append(f"{label:<{wide}}{a}   {b}")

    out += ["", "What the columns mean:"]
    out += [f"  {m.title.format(low=low)}: {m.what}" for m in MEASURES]
    return "\n".join(out)


def _cell(row: dict, key: str, m: Measure) -> str:
    value = row["measures"].get(key)
    return "-" if value is None else _show(value[0], m)


def _show(value: float, m: Measure) -> str:
    return f"{value:.0%}" if m.share else f"{value:.1f}"


def noise(results: dict) -> str:
    """One line on how sure the numbers are: the biggest standard errors."""
    worst: dict[str, float] = {}
    for row in results["rows"].values():
        for key, (_, error) in row["measures"].items():
            base = key.split(":")[0]
            worst[base] = max(worst.get(base, 0.0), error)
    parts = [f"{m.key} {_show(2 * worst[m.key], m)}" for m in MEASURES if m.key in worst]
    return (
        f"Luck: with {results['fights']} fights a row, a number can be off by about "
        "this much either way (two standard errors, the worst row): " + ", ".join(parts) + "."
    )


# --- Comparing ----------------------------------------------------------------


def compare(old: dict, new: dict, config: LabConfig) -> list[str]:
    """What moved between two runs, one line for each row that changed.

    A number counts as moved when the change is more than `sigmas`
    standard errors (so it is unlikely to be the luck of the dice), and
    also big enough to care about (`min_share` for a share, `min_number`
    for anything else). Rows that are only in one run are listed too.
    """
    lines = []
    for key, row in new["rows"].items():
        before = old["rows"].get(key)
        if before is None:
            lines.append(f"{key}: new row")
            continue
        moved = []
        for name, (now, error) in row["measures"].items():
            if name not in before["measures"]:
                continue
            was, was_error = before["measures"][name]
            base, _, hero = name.partition(":")
            m = _BY_KEY[base]
            change = now - was
            enough = config.min_share if m.share else config.min_number
            if abs(change) < enough or abs(change) <= config.sigmas * math.hypot(error, was_error):
                continue
            label = f"{base} {hero}" if hero else base
            sign = "+" if change > 0 else "-"
            size = f"{abs(change) * 100:.0f}" if m.share else f"{abs(change):.1f}"
            moved.append(f"{label} {_show(was, m)} -> {_show(now, m)} ({sign}{size})")
        if moved:
            lines.append(f"{key}: " + ", ".join(moved))
    lines += [f"{key}: gone" for key in old["rows"] if key not in new["rows"]]
    return lines


# --- The command --------------------------------------------------------------


def lab_command(args, overrides: dict[str, object]) -> int:
    """`fastcombat lab`: play the lab, print it, save it, and compare if asked."""
    config = load_lab(Path(args.lab))
    if args.n is not None:
        if args.n < 1:
            raise NumbersError(f"--n: should be 1 or more, not {args.n}")
        config = _with(config, fights=args.n)
    if args.seed is not None:
        config = _with(config, seed=args.seed)
    only = [name.strip() for name in args.only.split(",")] if args.only else None
    known = [s.name for s in config.scenarios]
    for name in only or []:
        if name not in known:
            raise NumbersError(f"--only: there is no scenario {name!r} (there are: {', '.join(known)})")
    if args.show and args.show not in config.parties:
        raise NumbersError(
            f"--show: there is no party {args.show!r} (there are: {', '.join(config.parties)})"
        )
    # Read the run to compare with before anything is written, so comparing
    # with "latest" means the run before this one.
    old = json.loads(_saved(args.compare).read_text()) if args.compare else None

    started = time.monotonic()
    jobs = args.jobs or os.cpu_count() or 1
    results = run_lab(config, Path(args.numbers), overrides, only, jobs)
    took = time.monotonic() - started

    print(format_lab(results, config, args.show))
    print()
    print(noise(results))
    rows = len(results["rows"])
    print(f"Played {rows} rows of {config.fights} fights in {took:.0f} seconds.")

    OUT.mkdir(parents=True, exist_ok=True)
    text = json.dumps(results, indent=1) + "\n"
    for name in ["latest", *([args.save] if args.save else [])]:
        path = OUT / f"{name}.json"
        path.write_text(text)
        print(f"Saved to {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")

    if old is not None:
        print()
        print(f"What moved since {args.compare}:")
        if (old["fights"], old["seed"]) != (results["fights"], results["seed"]):
            print("  (the two runs did not play the same seeds, so expect more luck in this)")
        moved = compare(old, results, config)
        print("\n".join(f"  {line}" for line in moved) if moved else "  nothing moved")
    return 0


def _saved(name: str) -> Path:
    """A saved run: a name under out/lab/, or the path to a file."""
    path = Path(name) if name.endswith(".json") or "/" in name else OUT / f"{name}.json"
    if not path.is_file():
        raise NumbersError(f"--compare: there is no saved run {name!r} (looked for {path})")
    return path


def _with(config: LabConfig, **changes) -> LabConfig:
    return LabConfig(**{**config.__dict__, **changes})
