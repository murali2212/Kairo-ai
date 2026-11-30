"""Stage-1 routing rules (high precision; the classifier handles the rest).

Extended from atticus-mac's ``ask_route`` (MIT): show-me phrasing wins first,
then explicit long-job signals (research, documents, coding, video, posting,
sending, buying, installs, routines and watchers), then multi-clause commands,
then short easy asks (greetings, quick facts, single commands) unless they point
at the screen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kairo.assistant.contracts import Route

SHOW_RE = re.compile(
    r"\b(?:teach me|how (?:do|can|would|should) i|how to|walk me through|step by step|"
    r"show me (?:how|where|on (?:the |my )?screen|the steps|the way|which|what to)|"
    r"guide me|where (?:is|are|do i|can i|should i)|where's|"
    r"i (?:don'?t|do not) (?:know|understand) how|help me (?:find|understand|learn)|"
    r"point (?:to|at|out)|circle (?:the|it)|highlight (?:the|it)|draw|sketch|"
    r"visuali[sz]e|diagram|flow ?chart|mind map|what am i looking at|"
    r"(?:with|using|as) (?:a |an )?(?:diagram|graph|chart|drawing|picture|arrows)|"
    r"what does this (?:button|icon|option|setting) do|which button)\b"
)

AGENT_RE = re.compile(
    r"\b(?:"
    + "|".join(
        [
            r"research",
            r"deep dive",
            r"find out everything",
            r"write (?:a |an |me a |me an |my |the )?(?:\w+ )?(?:essay|report|blog|article|story|document|proposal|cover letter|resume|cv|script|thesis|paper|newsletter|book|chapter|post)",  # noqa: E501
            r"(?:create|make|build|design) (?:a |an |me a |me an |my )?(?:\w+ )?(?:presentation|deck|slides|spreadsheet|website|app|logo|reel|video|thumbnail|chrome extension|landing page|tool|bot|game)",  # noqa: E501
            r"(?:edit|cut|trim) (?:the |my |this )?(?:\w+ )?(?:video|vlog|reel|footage|movie|podcast|recording|clips?)",  # noqa: E501
            r"(?:add|burn) (?:captions|subtitles)",
            r"video editing",
            r"post (?:it |this |that |my |a )?(?:\w+ )?(?:on|to) (?:instagram|twitter|x|linkedin|facebook|youtube|reddit|threads)",  # noqa: E501
            r"schedule (?:a |my )?posts?",
            r"social media",
            r"(?:^|and |then )(?:send|reply to|respond to) (?:an? |the |all |this )?(?:\w+ )?(?:\w+ )?(?:email|mail|message|messages|text|whatsapp|dm|note)",  # noqa: E501
            r"and (?:email|send|post|share|message|text|whatsapp) (?:it|this|them|that)",  # noqa: E501
            r"(?:email|message|text|whatsapp|ping|dm) (?:my |the )?(?:boss|manager|team|mom|dad|[a-z]+ (?:on|that|about|saying))",  # noqa: E501
            r"book (?:a|an|me|my|the|tickets?)",
            r"buy",
            r"order (?:a |an |some |me )?\w+ from",
            r"purchase",
            r"pay (?:my|the)",
            r"apply to",
            r"install",
            r"set up",
            r"setup",
            r"configure",
            r"deploy",
            r"migrate",
            r"back ?up",
            r"debug",
            r"refactor",
            r"pull request",
            r"unit tests?",
            r"codebase",
            r"repo\b",
            r"(?:write|code) (?:a |an |me a )?(?:\w+ )?(?:function|script|program|class|game|extension|api)",  # noqa: E501
            r"fix (?:the |this |my )?bug",
            r"compare (?:the )?prices (?:of|across|for) (?!this|that)",
            r"budget plan",
            r"(?:whole|entire) (?:book|document|chapter|course|playlist|codebase|website|app)",  # noqa: E501
            r"plan (?:a|my) (?:\w+ )?(?:trip|itinerary|week|vacation)",
            r"organi[sz]e (?:my |the |all )?(?:\w+ )?(?:files|downloads|desktop|folders?|photos)",  # noqa: E501
            r"clean up (?:my |the )?(?:desktop|downloads|files|inbox)",
            r"go through (?:all|my|every)",
            r"for each",
            r"all of my",
            r"every (?:day|morning|evening|night|week|month|hour)",
            r"each (?:day|week|morning)",
            r"monitor",
            r"keep an eye on",
            r"watch (?:my|for|the)",
            r"(?:tell me|let me know) when (?!i'?m |i am |is |are )",
            r"notify me when",
            r"in the background",
            r"while i'?m away",
            r"over the next",
            r"take your time",
            r"transcribe",
            r"generate (?:\w+ )?content",
            r"manage my",
        ]
    )
    + r")\b"
)

SCREEN_RE = re.compile(
    r"\b(?:this|that|these|those|here|screen|window|page|tab|selected|selection|"
    r"highlighted|on my screen)\b"
)
CODE_RE = re.compile(
    r"\b(?:code|coding|codebase|program|programming|script|function|class|bug|debug|"
    r"refactor|repo|repository|pull request|commit|compile|unit tests?|python|"
    r"javascript|typescript|java|rust|golang|c\+\+|sql|regex|api endpoint|git|"
    r"github|vs code|stack trace|exception)\b"
)

_LEAD = re.compile(
    r"^(?:(?:hey|hi|yo|ok|okay|so|um+|uh+|please|can you|could you|would you|will you|"
    r"just|now|kairo|and|but|then|also|well|no|yeah|yes|sorry)\b\s*)+"
)
_THEN_ACT = re.compile(
    r"(?:\band\b|\bthen\b|,)\s+(?:also\s+|please\s+|then\s+)?(?:open|go|click|find|search|"  # noqa: E501
    r"look|play|send|type|write|tell|show|read|get|put|set|turn|start|close|quit|move|"
    r"save|solve|do|make|add|check|rename|copy|download|email|summari[sz]e|translate|"
    r"mute|create)\b"
)
_GREETING = re.compile(
    r"^(?:(?:hi|hey|hello|yo|thanks|thank you|good (?:morning|night|evening|afternoon)|"
    r"how are you|how'?s it going|what'?s up|bye|good bye)\b\s*)+(?:\w+\s*)?$"
)
_QUICK_Q = re.compile(
    r"^(?:what'?s?|what is|which|who|whose|when|define|how (?:many|much|far|long|old|"
    r"tall)|translate|convert|calculate|is it|will it|do i have|tell me a|give me a)\b"
)
_REASONING = re.compile(
    r"\b(?:"
    + "|".join(
        [
            r"pros and cons",
            r"(?:dis)?advantages",
            r"differences?",
            r"compare",
            r"comparison",
            r"summary",
            r"summari[sz]e",
            r"outline",
            r"explain",
            r"analy[sz]e",
            r"should i",
            r"emi",
            r"plan",
            r"in detail",
            r"my files",
            r"my emails",
            r"trade-?offs?",
            r"file",
            r"document",
            r"folder",
            r"last",
            r"latest",
            r"recent",
        ]
    )
    + r")\b"
)
_ONE_COMMAND = re.compile(
    r"^(?:open|launch|quit|close|minimi[sz]e|play|pause|resume|skip|mute|unmute|"
    r"turn (?:on|off)|set (?:a )?(?:reminder|alarm|timer)|remind me|add \w+ to my)\b"
)


@dataclass(frozen=True, slots=True)
class RuleHit:
    route: Route
    reason: str


def strip_lead(text: str) -> str:
    return _LEAD.sub("", text).strip()


def action_clauses(text: str) -> int:
    """1 + number of "and/then <verb>" joins."""
    return 1 + len(_THEN_ACT.findall(text))


def apply_rules(text: str) -> RuleHit | None:
    """High-precision stage-1 route for normalised ``text``, or None."""
    t = strip_lead(text)
    if not t:
        return None
    m = SHOW_RE.search(t)
    if m:
        return RuleHit(Route.SHOW, f"rule:show:{m.group(0)}")
    m = AGENT_RE.search(t)
    if m:
        return RuleHit(Route.AGENT, f"rule:agent:{m.group(0)}")
    clauses = action_clauses(t)
    if clauses >= 4:
        return RuleHit(Route.AGENT, f"rule:agent:{clauses} steps")
    if clauses >= 2:
        return RuleHit(Route.WORK, f"rule:work:{clauses} steps")
    words = len(t.split())
    if words <= 6 and _GREETING.match(t):
        return RuleHit(Route.EASY, "rule:easy:greeting")
    on_screen = bool(SCREEN_RE.search(t))
    if on_screen or _REASONING.search(t):
        return None
    if words <= 12 and _QUICK_Q.match(t):
        return RuleHit(Route.EASY, "rule:easy:quick question")
    if words <= 7 and _ONE_COMMAND.match(t):
        return RuleHit(Route.EASY, "rule:easy:one command")
    return None


__all__ = [
    "CODE_RE",
    "SCREEN_RE",
    "RuleHit",
    "action_clauses",
    "apply_rules",
    "strip_lead",
]
