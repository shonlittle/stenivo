"""A scripted 30-minute planning meeting and recorded model outputs per pass.

Written for Stenivo's tests (not real meeting content). Evidence refers to
line numbers in ``TRANSCRIPT``; the test maps them to segment ids. The
recorded outputs deliberately include restatements, an invented owner, an
invented due date and a citation of a line outside the window, so the
golden result proves validation and dedupe, not just pass-through.
"""

from __future__ import annotations

from typing import Any

# (minute, speaker, text) - one line every 50 seconds or so.
TRANSCRIPT: list[tuple[float, str, str]] = [
    (0.5, "Others", "Thanks for joining, the goal today is the beta launch plan."),
    (1.2, "Me", "Sounds good, I have the latest build numbers."),
    (2.0, "Others", "Crash rate is down to half a percent this week."),
    (3.1, "Me", "That's under our launch threshold of one percent."),
    (4.0, "Others", "So we agree the build quality is good enough to launch."),
    (5.2, "Others", "Next, pricing. Dana drafted the new pricing page."),
    (6.0, "Me", "We still don't know if the EU price includes VAT."),
    (7.3, "Others", "Dana will update the pricing page by Friday."),
    (8.1, "Me", "I'll check the VAT question with finance."),
    (9.4, "Others", "A risk is that the payment vendor may not support EU cards yet."),
    (10.5, "Others", "Let's lock it: the beta launches on the twentieth."),
    (11.6, "Me", "Agreed, the twentieth for the beta launch."),
    (12.8, "Others", "Marketing needs the announcement copy a week before."),
    (14.0, "Me", "Someone should write the announcement copy."),
    (15.2, "Others", "The beta goes out on the twentieth, everyone clear?"),
    (16.5, "Me", "Yes, clear."),
    (17.7, "Others", "Support needs a runbook for the launch week."),
    (19.0, "Me", "I'll write the support runbook by next Wednesday."),
    (20.2, "Others", "Finance just confirmed: EU prices include VAT."),
    (21.4, "Me", "Great, then the pricing page can show one EU price."),
    (22.6, "Others", "The payment vendor still hasn't answered about EU cards."),
    (24.0, "Me", "Let's keep that as an open risk."),
    (25.3, "Others", "Should we invite external testers or only customers?"),
    (26.5, "Me", "Let's decide that next week."),
    (27.8, "Others", "Recap: launch on the twentieth, pricing by Friday, runbook by Wednesday."),
    (29.5, "Me", "Thanks everyone."),
]

# Passes cover lines [start, end) of the transcript, every ~5 minutes.
PASS_WINDOWS: list[tuple[int, int]] = [(0, 5), (5, 10), (10, 15), (15, 18), (18, 22), (22, 26)]

# Recorded outputs. Items use line numbers as evidence; "ref" names an item
# created earlier (resolved to its id by the test).
PASSES: list[dict[str, Any]] = [
    {
        "rolling_summary": "Beta launch planning; build quality is good enough to launch.",
        "add": [
            {"kind": "discussion_point", "text": "Crash rate is down to 0.5%", "evidence": [2, 3]},
            {"kind": "decision", "text": "Build quality is good enough to launch", "evidence": [4]},
        ],
    },
    {
        "rolling_summary": "Launch quality agreed; pricing page and EU VAT discussed.",
        "add": [
            {
                "kind": "action_item",
                "text": "Update the pricing page",
                "owner": "Dana",
                "due_text": "by Friday",
                "evidence": [7],
            },
            {
                "kind": "action_item",
                "text": "Check the VAT question with finance",
                "owner": "Me",
                "due_text": "tomorrow",  # invented: nobody said tomorrow
                "evidence": [8],
            },
            {"kind": "open_question", "text": "Does the EU price include VAT?", "evidence": [6]},
            {
                "kind": "risk",
                "text": "Payment vendor may not support EU cards",
                "evidence": [9],
            },
            # Restates pass 1 and cites a line outside this window (allowed: known evidence).
            {"kind": "decision", "text": "Build quality is good enough to launch", "evidence": [4]},
        ],
    },
    {
        "rolling_summary": "Beta launch date set for the twentieth.",
        "add": [
            {"kind": "decision", "text": "Beta launches on the twentieth", "evidence": [10, 11]},
            {
                "kind": "action_item",
                "text": "Write the announcement copy",
                "owner": "Sam",  # invented: nobody named Sam
                "evidence": [12, 13],
            },
            {"kind": "decision", "text": "The beta launches on the twentieth", "evidence": [14]},
        ],
    },
    {
        "rolling_summary": "Launch on the twentieth; support runbook needed.",
        "add": [
            {
                "kind": "action_item",
                "text": "Write the support runbook",
                "owner": "Me",
                "due_text": "by next Wednesday",
                "evidence": [16, 17],
            }
        ],
    },
    {
        "rolling_summary": "VAT answered; vendor risk remains open.",
        "resolve": [
            {
                "ref": "Does the EU price include VAT?",
                "resolution": "Yes, EU prices include VAT",
                "evidence": [18],
            }
        ],
        "update": [
            {"ref": "Payment vendor may not support EU cards", "evidence": [20, 21]},
            {"ref": "Check the VAT question with finance", "status": "done", "evidence": [18]},
        ],
    },
    {
        "rolling_summary": "Open question on testers; recap of dates.",
        "add": [
            {
                "kind": "open_question",
                "text": "Invite external testers or only customers?",
                "evidence": [22, 23],
            },
            {"kind": "decision", "text": "Beta launch on the twentieth", "evidence": [24]},
            {"kind": "follow_up", "text": "Decide on external testers next week", "evidence": [99]},
        ],
    },
]

# Expected final notes: (kind, text, owner, due_text, status, resolution, evidence lines)
EXPECTED: list[tuple[str, str, str | None, str | None, str | None, str | None, list[int]]] = [
    ("discussion_point", "Crash rate is down to 0.5%", None, None, None, None, [2, 3]),
    ("decision", "Build quality is good enough to launch", None, None, None, None, [4]),
    ("action_item", "Update the pricing page", "Dana", "by Friday", "open", None, [7]),
    ("action_item", "Check the VAT question with finance", "Me", None, "done", None, [8, 18]),
    (
        "open_question",
        "Does the EU price include VAT?",
        None,
        None,
        None,
        "Yes, EU prices include VAT",
        [6, 18],
    ),
    ("risk", "Payment vendor may not support EU cards", None, None, None, None, [9, 20, 21]),
    ("decision", "Beta launches on the twentieth", None, None, None, None, [10, 11, 14, 24]),
    ("action_item", "Write the announcement copy", None, None, "open", None, [12, 13]),
    ("action_item", "Write the support runbook", "Me", "by next Wednesday", "open", None, [16, 17]),
    (
        "open_question",
        "Invite external testers or only customers?",
        None,
        None,
        None,
        None,
        [22, 23],
    ),
]
