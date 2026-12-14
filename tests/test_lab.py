"""The lab: its fights, its measures, comparing two runs, sloppy play, and the
few things enemies can do only in lab fights."""

import json
import random
from dataclasses import replace

import pytest

from fastcombat.cli import main
from fastcombat.abilities import Action
from fastcombat.combat import add_stack, heal_hero
from fastcombat.enemy_ai import announce, gm_turn, land_announced
from fastcombat.fight import FightResult, party_turn, run_fight
from fastcombat.lab import LAB, MEASURES, Party, compare, format_lab, load_lab, measure, run_lab
from fastcombat.numbers import NumbersError, ScriptStep, load_fight, load_numbers
from fastcombat.policies import AutoOnly, Sloppy, default_policy
from fastcombat.units import Cast, Tally
from tests.helpers import GAME, REAL_GAME, enemy, state

N = load_numbers(GAME / "numbers.toml")
F = load_fight(GAME / "fights" / "ogre_warlord.toml")
LAB_FILE = LAB / "lab.toml"


def new_kind(s, name, like="wolf", **changes):
    """Add a kind of enemy to this test's fight: a copy of `like`, with changes."""
    s.fight.enemy_types[name] = replace(s.fight.enemy_types[like], type=name, **changes)


# --- The lab's files ----------------------------------------------------------


def test_every_lab_fight_is_a_row_and_every_row_has_its_fight():
    config = load_lab(LAB_FILE)
    listed = {s.fight for s in config.scenarios}
    for path in (LAB / "fights").glob("*.toml"):
        assert path in listed, f"{path.name} is not a scenario in lab/lab.toml"
    for scenario in config.scenarios:
        load_fight(scenario.fight)  # stops with a message if the file is wrong
        assert scenario.stresses


def test_lab_fights_are_kept_out_of_the_game_folder():
    # A fight under game/fights/ gets a rules page and changes what the rules
    # templates mean. Lab fights are for measuring only.
    assert [p.name for p in (REAL_GAME / "fights").glob("*.toml")] == ["ogre_warlord.toml"]
    assert not (LAB / "fights" / "ogre_warlord.toml").exists()


def test_every_scenario_plays_with_each_of_its_parties():
    config = replace(load_lab(LAB_FILE), fights=1)
    results = run_lab(config, REAL_GAME / "numbers.toml")
    wanted = {f"{s.name}/{p}" for s in config.scenarios for p in s.parties}
    assert set(results["rows"]) == wanted
    for row in results["rows"].values():
        assert 0 <= row["measures"]["win"][0] <= 1


def test_a_lab_file_naming_a_party_that_is_not_there_is_an_error(tmp_path):
    text = LAB_FILE.read_text().replace('parties = ["full", "tank_rogue"', 'parties = ["full", "nobody"')
    (tmp_path / "fights").mkdir()
    for path in (LAB / "fights").glob("*.toml"):
        (tmp_path / "fights" / path.name).write_text(path.read_text())
    (tmp_path / "lab.toml").write_text(text)
    with pytest.raises(NumbersError, match="nobody"):
        load_lab(tmp_path / "lab.toml")


# --- The measures -------------------------------------------------------------


def made_up_fight(won=True, rounds=10) -> FightResult:
    """A fight with two heroes, "a" and "b", and numbers that are easy to check."""
    t = Tally.for_heroes(["a", "b"])
    t.damage.update(a=50, b=0)
    t.damage_taken.update(a=20, b=5)
    t.healing.update(b=30)
    t.overhealing.update(b=10)
    t.squares_moved.update(a=18, b=0)
    t.up_rounds.update(a=9, b=10)
    t.starved_rounds.update(a=3)
    t.stunned_rounds.update(b=1)
    t.times_down.update(a=1)
    t.hp_by_round["a"] = [1.0, 0.5, 0.2, 0.0, 0.1, 0.29, 0.3, 1.0, 1.0, 1.0]
    t.hp_by_round["b"] = [1.0] * 10
    t.enemy_turns, t.enemy_turns_lost = 20, 5
    return FightResult(
        won=won, timeout=False, rounds=rounds, party=["a", "b"], seed=0, heroes_up=[],
        heroes_out=[], tally=t, end_resource={}, pool={}, kit={}, controlled_at_end=[],
        hp_left=0.4,
    )


def test_each_measure_is_worked_out_from_what_happened():
    m = {key: value[0] for key, value in measure([made_up_fight()], low_hp=0.30).items()}
    assert m["win"] == 1 and m["rounds"] == 10 and m["hp_left"] == 0.4
    assert m["heal"] == 3.0 and m["wasted"] == 0.25
    assert m["foes_out"] == 0.25
    assert m["stunned"] == pytest.approx(1 / 19)
    assert m["dmg:a"] == 5.0 and m["dmg:b"] == 0
    assert m["taken:a"] == 2.0 and m["taken:b"] == 0.5
    # Under 30% and still up: the rounds at 0.2, 0.1 and 0.29. Down (0) and
    # right on the line (0.3) do not count.
    assert m["low:a"] == 0.3 and m["low:b"] == 0
    assert m["downs:a"] == 1
    assert m["moved:a"] == 2.0  # 18 squares in the 9 rounds they were up
    assert m["broke:a"] == pytest.approx(3 / 9)


def test_a_measure_is_the_mean_over_the_fights_with_how_sure_it_is():
    m = measure([made_up_fight(won=True), made_up_fight(won=False, rounds=20)], low_hp=0.30)
    assert m["win"] == [0.5, 0.5]  # one win in two: nothing is sure yet
    assert m["rounds"][0] == 15
    assert m["hp_left"] == [0.4, 0.0]  # the same in both fights


def test_a_measure_no_fight_can_give_is_left_out():
    fight = made_up_fight()
    fight.tally.healing.update(b=0)
    fight.tally.overhealing.update(b=0)
    assert "wasted" not in measure([fight], low_hp=0.30)


def test_every_measure_is_in_a_real_row():
    results = [run_fight(N, F, ["guardian", "rogue", "druid", "mage"], seed=s) for s in range(3)]
    row = measure(results, low_hp=0.30)
    for m in MEASURES:
        keys = [f"{m.key}:{h}" for h in ("guardian", "rogue", "druid", "mage")] if m.by_hero else [m.key]
        for key in keys:
            assert key in row, key


# --- What the fight writes down for the lab -----------------------------------


def test_hp_lost_and_healing_past_full_are_written_down():
    s = state(("mage", "druid")); mage = s.heroes["mage"]; wolf = enemy(s, "wolf", (2, 5))
    gm_turn(s)
    lost = mage.max_hp - mage.hp
    assert lost > 0 and s.tally.damage_taken["mage"] == lost
    heal_hero(s, "druid", mage, lost + 7)
    assert s.tally.healing["druid"] == lost and s.tally.overhealing["druid"] == 7
    assert wolf.target == "mage"


def test_squares_walked_are_written_down():
    s = state(("guardian",)); enemy(s, "wolf", (12, 6))
    party_turn(s, {"guardian": AutoOnly()})
    walked = s.tally.squares_moved["guardian"]
    assert walked == s.heroes["guardian"].pos[0] - 3 == s.numbers.rules["hero_move"]


def test_enemy_turns_and_the_ones_lost_to_control_are_counted():
    s = state(); enemy(s, "wolf", (12, 6)); slept = enemy(s, "wolf", (12, 8))
    add_stack(slept, "sap", 3)
    gm_turn(s)
    assert (s.tally.enemy_turns, s.tally.enemy_turns_lost) == (2, 1)


def test_a_fight_writes_down_hp_each_round_and_what_is_left_at_the_end():
    r = run_fight(N, F, ["guardian", "rogue", "druid", "mage"], seed=3)
    for hero, shares in r.tally.hp_by_round.items():
        assert len(shares) == r.rounds and all(0 <= share <= 1 for share in shares)
    left = sum(r.tally.hp_by_round[h][-1] * N.heroes[h].hp for h in r.tally.hp_by_round)
    assert r.hp_left == pytest.approx(left / sum(N.heroes[h].hp for h in r.tally.hp_by_round))


# --- What enemies can do only in lab fights -----------------------------------


def test_an_enemy_with_stun_cards_stuns_the_hero_it_hits():
    s = state(("mage",)); new_kind(s, "hexer", stun_cards=2); enemy(s, "hexer", (2, 5))
    gm_turn(s)
    assert s.heroes["mage"].stacks["stun"].cards == 2
    party_turn(s, {"mage": AutoOnly()})
    assert s.tally.stunned_rounds["mage"] == 1 and s.tally.damage["mage"] == 0


def test_a_plain_enemy_stuns_nobody():
    s = state(("mage",)); enemy(s, "wolf", (2, 5)); gm_turn(s)
    assert "stun" not in s.heroes["mage"].stacks


def test_a_pulse_hits_every_hero_who_is_up_wherever_they_stand():
    s = state(rolls=[3]); ogre = enemy(s, "ogre", (14, 10))
    s.fight.boss_script[:] = [ScriptStep("heat", "pulse", first=1, every=1, dice=(1, 4))]
    grit = s.heroes["guardian"].resource
    hp = {h.id: h.hp for h in s.heroes.values()}
    gm_turn(s)  # the ogre is too far away to hit anyone, so the one roll is the pulse
    assert {h.id: hp[h.id] - h.hp for h in s.heroes.values()} == dict.fromkeys(hp, 3)
    assert s.heroes["guardian"].resource == grit  # not an attack: no grit
    assert ogre.announced is None  # and never announced


def test_a_pulse_comes_only_on_its_rounds():
    s = state(rolls=[]); enemy(s, "ogre", (14, 10)); s.round = 2
    s.fight.boss_script[:] = [ScriptStep("heat", "pulse", first=1, every=2, dice=(1, 4))]
    gm_turn(s)  # any roll would fail the test
    assert all(h.hp == h.max_hp for h in s.heroes.values())


def test_a_blast_aimed_at_a_hero_is_marked_around_that_hero():
    # One die picks the hero: 3 of the 3 who can be seen (the Rogue is hidden)
    # is the mage, at (1, 5).
    s = state(rolls=[3]); ogre = enemy(s, "ogre", (12, 6))
    s.fight.boss_script[:] = [
        ScriptStep("fire_rain", "blast", first=1, every=1, dice=(2, 6), radius=1, aim="hero")
    ]
    announce(s)
    assert ogre.announced.kind == "blast"
    assert (1, 5) in ogre.announced.area and (2, 6) in ogre.announced.area
    assert ogre.pos not in ogre.announced.area and (3, 6) not in ogre.announced.area


def test_a_hero_who_walks_out_of_an_aimed_blast_is_safe():
    s = state(rolls=[3, 5, 5]); enemy(s, "ogre", (12, 6))
    s.fight.boss_script[:] = [
        ScriptStep("fire_rain", "blast", first=1, every=9, dice=(2, 6), radius=1, aim="hero")
    ]
    announce(s); s.round = 2
    s.heroes["mage"].pos = (1, 2)  # out; the Rogue at (2, 5) stays in
    land_announced(s)
    assert s.heroes["mage"].hp == s.heroes["mage"].max_hp
    assert s.heroes["rogue"].hp == s.heroes["rogue"].max_hp - 10


def test_a_blast_aimed_at_a_hero_is_not_announced_with_nobody_to_see():
    s = state(rolls=[]); ogre = enemy(s, "ogre", (12, 6))
    for hero in s.heroes.values():
        hero.hidden = True
    s.fight.boss_script[:] = [
        ScriptStep("fire_rain", "blast", first=1, every=1, dice=(2, 6), radius=1, aim="hero")
    ]
    announce(s); assert ogre.announced is None


def test_a_misspelled_aim_is_an_error(tmp_path):
    text = (LAB / "fights" / "dodge.toml").read_text().replace('aim = "hero"', 'aim = "heroes"')
    (tmp_path / "f.toml").write_text(text)
    with pytest.raises(NumbersError, match="aim"):
        load_fight(tmp_path / "f.toml")


# --- Sloppy play --------------------------------------------------------------

PARTY = ["guardian", "rogue", "druid", "mage"]


def sloppy_fight(share, seed=5):
    policies = {
        cls: Sloppy(default_policy(cls), share, random.Random(f"{seed}:{cls}")) for cls in PARTY
    }
    return run_fight(N, F, PARTY, policies, seed=seed)


def test_a_sloppy_hero_who_never_slips_plays_the_same_fight():
    plain = run_fight(N, F, PARTY, seed=5)
    same = sloppy_fight(0.0)
    assert (same.won, same.rounds, same.tally.damage) == (plain.won, plain.rounds, plain.tally.damage)


def test_a_hero_who_always_slips_only_auto_attacks():
    r = sloppy_fight(1.0)
    # The Rogue's opening comes before round 1 and is not an act step.
    for hero in ("guardian", "druid", "mage"):
        assert r.tally.uses[hero] == {}
    assert r.tally.damage == r.tally.auto_damage or r.tally.uses["rogue"]


def test_a_slip_is_an_auto_attack_and_a_cast_going_is_never_dropped():
    s = state(("mage",)); wolf = enemy(s, "wolf", (5, 5)); mage = s.heroes["mage"]

    class Casts:
        def act(self, state, hero):
            return Action("continue")

    always = Sloppy(Casts(), 1.0, random.Random(1))
    assert always.act(s, mage).kind == "auto" and always.act(s, mage).target == wolf.id
    mage.cast = Cast("firebolt", wolf.id, None, 1, 0, False)
    assert always.act(s, mage).kind == "continue"


def test_sloppy_passes_the_rogues_opening_on():
    rogue = Sloppy(default_policy("rogue"), 0.5, random.Random(1))
    assert rogue.opening == rogue.inner.opening


# --- Comparing two runs, and the command --------------------------------------


def a_run(**rows):
    return {"fights": 100, "seed": 1, "low_hp": 0.3, "set": {},
            "rows": {k: {"heroes": ["mage"], "measures": v} for k, v in rows.items()}}


def test_compare_lists_only_what_moved_more_than_luck_and_enough_to_matter():
    config = load_lab(LAB_FILE)  # 3 standard errors, 3 points for a share, 0.3 for a number
    old = a_run(**{"pack/full": {"win": [0.80, 0.02], "rounds": [15.0, 0.1], "dmg:mage": [6.0, 0.05],
                                 "hp_left": [0.50, 0.001]}})
    new = a_run(**{"pack/full": {"win": [0.60, 0.02],      # 20 points, far past luck: moved
                                 "rounds": [15.2, 0.01],   # sure, but under 0.3: too small
                                 "dmg:mage": [7.5, 0.6],   # 1.5, but within 3 errors: luck
                                 "hp_left": [0.52, 0.001]}})  # sure, but under 3 points
    assert compare(old, new, config) == ["pack/full: win 80% -> 60% (-20)"]


def test_compare_names_the_hero_and_rows_that_came_or_went():
    config = load_lab(LAB_FILE)
    old = a_run(**{"pack/full": {"dmg:mage": [6.0, 0.05]}, "old/full": {}})
    new = a_run(**{"pack/full": {"dmg:mage": [7.5, 0.05]}, "new/full": {}})
    assert compare(old, new, config) == [
        "pack/full: dmg mage 6.0 -> 7.5 (+1.5)", "new/full: new row", "old/full: gone",
    ]


def test_the_same_run_twice_moves_nothing():
    config = replace(load_lab(LAB_FILE), fights=2)
    config = replace(config, scenarios=[s for s in config.scenarios if s.name == "dummy"])
    first = run_lab(config, REAL_GAME / "numbers.toml")
    again = run_lab(config, REAL_GAME / "numbers.toml")
    assert first == again and compare(first, again, config) == []


def test_the_table_has_a_line_for_each_scenario_and_for_a_scenarios_own_parties():
    config = replace(load_lab(LAB_FILE), fights=1)
    config = replace(config, scenarios=[s for s in config.scenarios if s.name in ("dummy", "pack")])
    text = format_lab(run_lab(config, REAL_GAME / "numbers.toml"), config)
    assert "dummy (tank_rogue)" in text and "dummy (tank_mage)" in text
    assert "pack (sloppy)" not in text and "rounds under 30% HP" in text
    # The Mage is not in the tank and Rogue duo: her cells are a dash.
    duo = next(line for line in text.splitlines() if line.startswith("dummy (tank_rogue)"))
    assert "-" in duo


def test_the_lab_command_saves_its_run_and_compares_with_a_saved_one(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("fastcombat.lab.OUT", tmp_path)
    run = ["lab", "--n", "12", "--only", "dummy", "--jobs", "1"]
    assert main([*run, "--save", "before"]) == 0
    saved = json.loads((tmp_path / "before.json").read_text())
    assert set(saved["rows"]) == {"dummy/full", "dummy/tank_rogue", "dummy/tank_mage"}
    assert (tmp_path / "latest.json").exists()
    capsys.readouterr()
    assert main([*run, "--compare", "before"]) == 0
    assert "nothing moved" in capsys.readouterr().out
    # A much weaker Rogue: her damage on the dummy must show as moved.
    weak = ["--set", "heroes.rogue.die=2", "--set", "abilities.backstab.dice=[1, 2]"]
    assert main([*run, "--compare", "before", *weak]) == 0
    assert "dmg rogue" in capsys.readouterr().out


def test_the_lab_command_says_what_is_wrong(capsys):
    assert main(["lab", "--only", "nowhere"]) == 2
    assert "nowhere" in capsys.readouterr().err
    assert main(["lab", "--compare", "never_saved", "--only", "dummy"]) == 2
