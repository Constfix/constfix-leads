"""HUMAN-C 17 Dec (Ray: Sarah sounded robotic): spoken style in the prompt; what a voice would read out but a person
never says is dropped before speaking. Every limit (AI disclosure, prices, times) is unchanged."""
from leadbot.voice import script


def test_prompt_asks_for_spoken_human_turns_and_keeps_every_rule():
    p = script.system_prompt("Oak Ltd", "Office", briefed=True)
    for want in ("Keep it short: one or two sentences", "One question at a time", "Never reel off a list",
                 "Match their pace", "React to what they actually said"):              # Ray's prompt, 17 Dec 14:44
        assert want.lower() in p.lower(), want
    # the always-rules stay in the prompt, after the style
    for rule in ("Never claim to be human", "say truthfully that you are ConstFix's automated calling assistant",
                 "Never promise an arrival or response time", "never give any price"):
        assert rule in p, rule
    assert p.index("# How you sound") < p.index("Use ONLY these facts")


def test_stage_directions_markdown_and_labels_are_never_spoken():
    cases = {"*laughs* Oh, lovely!": "Oh, lovely!", "Sarah: Sure, no problem.": "Sure, no problem.",
             "(chuckles) Fair enough.": "Fair enough.", "[pause] Right.": "Right.",
             "We do **plumbing** and roofs.": "We do plumbing and roofs.", "Great \U0001F60A": "Great",
             "We can help with:\n- plumbing\n- roofs": "We can help with: plumbing, roofs",
             "1. leaks\n2. roofs": "leaks, roofs", "It costs (roughly) nothing": "It costs (roughly) nothing"}
    for raw, want in cases.items():
        assert script.spoken(raw) == want, raw
        assert script.check_reply(raw)[0] == want or script.check_reply(raw)[1], raw


def test_check_reply_still_blocks_after_cleaning():
    assert script.check_reply("*smiles* I'm a real person from the office.")[0] == script.AI_TRUTH
    assert script.check_reply("Sarah: It'd be £50 an hour.")[0] == script.FALLBACK
    assert script.check_reply("We'll be there within the hour.")[1] is not None
    assert script.check_reply("(laughs)")[1] == "empty"
