"""Play a synthetic Persona run offline from a checkout (uv run python -m scripts.persona_walkthrough)."""

import argparse
from pathlib import Path

from usagectl import persona, persona_card as card, persona_copy as words, persona_publish as publisher
from usagectl import persona_report as report, persona_sessions as sessions, persona_social as social


def question(text, options, note=None):
    return [text, *([note] if note else []), *("- " + option for option in options)]


def walkthrough(html_path=None):
    rows = [{"turns": 1 if index < 8 else 3, "active_seconds": 650 if index >= 16 else 90,
             "interrupts": int(8 <= index < 12), "redirected": False, "mid_turns": int(12 <= index < 15),
             "files": {"code": 1} if index < 10 else {},
             "tools": {"read": 1} if index < 36 else {}, "commands": {}} for index in range(40)]
    shares = card.shares(sessions.local_label(row) for row in rows)
    scores = card.percentages(shares)
    code = card.type_for(scores)
    fields = publisher.payload(code, "codex", scores, "Avery Example", "Sample City")
    fields["midturn"] = persona._midturn_percentage(rows)
    url = "https://instruments.example/dem01"
    read_result = words.READ_RESULT.format(logs=60, seconds=2)
    progress = [words.STEP_COMPLETE.format(step=words.READ_STEP, result=read_result), *(
        words.STEP_COMPLETE.format(step=step, result=card.axis_result(index, scores[index]))
        for index, step in enumerate(words.AXIS_STEPS))]
    terminal_question = words.PUBLISH_RESULT_QUESTION.format(name=card.TYPES[code][0], code=code)
    lines = [words.WALKTHROUGH_INTRO, words.START, words.WALKTHROUGH_SCAN, *progress, words.WALKTHROUGH_ORCA,
             "", "```", report.plain(code, shares, 2, method=card.METHOD).rstrip("\n"), "```", words.WALKTHROUGH_PNG,
             "", words.PUBLISH_INVITATION, words.WALKTHROUGH_TURN_END,
             words.WALKTHROUGH_PERSON.format(answer="Yes"), *question(words.PUBLISH_QUESTION, words.PUBLISH_OPTIONS),
             "", words.WALKTHROUGH_TERMINAL, *question(terminal_question, words.PUBLISH_OPTIONS, words.PUBLISH_NOTE),
             words.WALKTHROUGH_PERSON.format(answer=words.PUBLISH_OPTIONS[1]), words.PROFILE_QUESTION,
             words.WALKTHROUGH_PERSON.format(answer=f"{fields['name']}, {fields['location']}"),
             words.WALKTHROUGH_PREVIEW, words.WALKTHROUGH_ORCA_PREVIEW, persona._preview_text(fields).rstrip("\n"),
             *question(words.CONFIRM_QUESTION, words.CONFIRM_OPTIONS),
             words.WALKTHROUGH_PERSON.format(answer=words.CONFIRM_OPTIONS[0]),
             words.WALKTHROUGH_LINK, words.PUBLISHED.format(url=url),
             words.REMOVE_WITH.format(command=persona._remove_command("dem01")),
             *question(words.POST_QUESTION, words.POST_OPTIONS)]
    for destination, editor, option in zip(("x", "linkedin"), ("X", "LinkedIn"), words.POST_OPTIONS):
        lines.extend(("", words.WALKTHROUGH_PERSON.format(answer=option), words.WALKTHROUGH_EDITOR.format(editor=editor),
                      social.post_text(code, destination),
                      words.SHARE_LINK.format(url=url), words.EDITOR_NOTE))
        if destination == "linkedin":
            lines.append(words.LINKEDIN_TAG_NOTE)
    if html_path is not None:
        persona._write(html_path, report.html(code, shares, 2, method=card.METHOD))
        lines.append(words.HTML_SAVED.format(path=html_path))
    example_home = Path("/example-home")
    lines.extend(("", words.WALKTHROUGH_NOTICE, persona._notice(example_home / ".usagectl-persona/codex", [
        example_home / ".claude/projects", example_home / ".codex/sessions",
    ], "codex").rstrip("\n"), "", words.WALKTHROUGH_GALLERY, "```"))
    for instrument, drawing in report.DRAWINGS.items():
        lines.extend((words.TITLE.format(name=card.TYPES[instrument][0], code=instrument,
                                        family=card.FAMILIES[instrument[:2]]), drawing, ""))
    return "\n".join([*lines, "```"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=words.WALKTHROUGH_INTRO)
    parser.add_argument("--html", type=Path, help=words.REPORT_HELP)
    print(walkthrough(parser.parse_args().html))
