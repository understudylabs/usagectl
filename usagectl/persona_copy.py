"""User-facing wording for Persona."""

CLI_HELP = "find your coding instrument from local Claude Code and Codex sessions"
QUICK_HELP = "  persona     coding instrument from local Claude Code and Codex sessions"
DESCRIPTION = "Score every typed session in the last {days} days on this laptop."
PRIVACY_HELP = ("Reports use token counts and metadata; only Persona reads typed messages. "
                "Reports make no outbound requests; Persona publication is opt-in.")
AGENT_HELP = "agent hosting Persona; both log sources are read"
CARD_THEME_HELP = "card style: blue (default) or white"
NOTICE_HELP = "show what Persona reads, without opening any sessions"
FINISH_HELP = "show the saved result again without reading sessions"
REPORT_HELP = "write a self-contained HTML report from your last result"
SHARE_HELP = "optionally print four on-device scores; run in your own terminal"
POST_HELP = "open a post editor without posting"
IMAGE_HELP = "copy the standard PNG or print its path; open no browser"
PUBLISHED_HELP = "use the link of this saved publication instead of the fallback link"
LINKEDIN_HELP = "try LinkedIn's share-offsite editor instead"
CLIPBOARD_HELP = "copy the standard PNG on macOS, or print its path"
PUBLISH_HELP = "publish a card after approving the outgoing fields"
PREVIEW_HELP = "print the exact outgoing fields without sending"
CONFIRM_HELP = "publish the exact preview approved in chat"
UNPUBLISH_HELP = "remove a published card using its private deletion receipt"
UNPUBLISH_ID_HELP = "defaults to the most recent saved publication"

START = "Okay, let's do it."
PUBLISH_QUESTION = "Publish your card?"
PUBLISH_NOTE = "Only the result is sent, never your sessions."
PUBLISH_RESULT_QUESTION = "You're the {name} ({code}). " + PUBLISH_QUESTION
PUBLISH_INVITATION = "Want to publish it? " + PUBLISH_NOTE
PUBLISH_OPTIONS = ("Publish anonymously", "Publish with my name", "Don't publish")
PROFILE_QUESTION = "What name should appear on your card? You can add a place, separated by a comma."
CONFIRM_QUESTION = "Publish exactly this?"
CONFIRM_OPTIONS = ("Publish", "Cancel")
POST_QUESTION = "Post it?"
POST_OPTIONS = ("Post on X", "Post on LinkedIn", "Skip")
OPTION_LINE = "  {number}. {option}"
OPTION_PROMPT = "Type {numbers} or {last}: "
OPTION_AGAIN = "Not one of the options."
EDITOR_NOTE = "Post editor opened. Check that the card is visible before clicking Post yourself; nothing has been posted."
HTML_TITLE = "Your instrument"

NO_BUILD_EVIDENCE = "Builder: not enough to measure. No typed sessions recorded tool calls. No card made."
TOO_FEW = "Only {count} typed sessions found; need at least {minimum}. No card made."
READ_FOLDERS = "Read: {folders}"
MORE_FOLDERS = ("Sessions in other folders? Set CLAUDE_CONFIG_DIR or CODEX_HOME to a comma-separated list of "
                "folders, including the ones above, and run again.")
BUSY = "A Persona command is still running. Wait for it before retrying."
OLD_RESULT = "This Persona result is from an earlier version. Run Persona again."
NO_RESULT = "No saved Persona result. Run Persona first."
SHARE = "Print these scores for you to share yourself? Nothing will be sent. [y/N] "
NO_PIPED_APPROVAL = "Run this yourself in a terminal; piped consent is not accepted."
NO_PIPED_SHARING = "Review scores yourself in a terminal; piped sharing is not accepted."
PRIVATE_FOLDER = "Persona needs a private output folder (permissions 0700)."
SYMLINK = "Persona does not read saved data through a symbolic link."
LOCAL_DATA_ERROR = "Persona could not read or save local data. Check file permissions and start again."
EDITOR_ERROR = "Could not open the post editor or copy to the clipboard. Your saved card is unchanged."
INTERRUPTED = "Interrupted."
PARALLEL_FALLBACK = "Persona’s parallel parser stopped unexpectedly; retrying serially."

NOTICE_SOURCE = "Persona reads Claude Code and Codex messages, tool activity and session metadata from the last {days} days:"
NOTICE_LOCAL = "Fixed rules on this laptop score every typed session. Persona sends no session text to a model or to Orchestra."
NOTICE_ORCA = "If available, Persona uses local Orca session and dispatch IDs to credit worker builds to their bot chat."
NOTICE_CHAT = "Your agent shows your result in chat, so its provider can see that result."
NOTICE_CARD = "Card files and scores are saved under {folder}/"
NOTICE_CACHE = ("The private cache uses log file paths as keys and stores session IDs, counts, categories, "
                "timestamps, and short digests, but no message text.")
CLEAR_CACHE = "To clear it, delete ~/.usagectl-persona/session-summaries.cache."
READ_STEP = "Reading your sessions…"
READING = "[{bar}] {done:,}/{total:,} log files · {seconds:d} s"
READ_RESULT = "{logs:,} logs ({seconds:d} s)"
AXIS_STEPS = ("Explorer or Builder?", "Pair or Delegator?", "Free spirit or Controller?", "Sprinter or Marathoner?")
AXIS_COMPLETE = "✓"
STEP_PROGRESS = "{step:<34}{progress} {spinner}"
STEP_COMPLETE = "{step:<34}{result}"
TITLE = "The {name} · {code} · {family}"
INSTRUMENT_NAME = "The {name}"
AXIS_SHARES = (
    "You changed code in {percent}% of your sessions{tools}{sample}.",
    "{percent}% of your sessions were a single request handed over{sample}.",
    "You stepped in during {percent}% of your multi-message sessions{sample}.",
    "{percent}% of your sessions ran long{sample}.",
)
AXIS_EXPLANATIONS = (
    "Edits and commits; notes and docs alone do not count.",
    "One request handed over, or many turns together.",
    "Stops, refusals and redirections in multi-message sessions.",
    "At least 10 active minutes or 8 messages from you.",
)
AXIS_WITH_TOOLS = " with tools"
AXIS_COUNT = " ({count} of {total})"
AXIS_VERDICT = "More of {article} {side} than most developers"
AXIS_NEAR_VERDICT = "Leaning {side}, close to most developers"
AXIS_LINE_VERDICT = "{side} side of the line"
AXIS_NEAR_LINE_VERDICT = "Leaning {side}, close to the line"
AXIS_TYPICAL = "A typical developer: {line}%."
AXIS_CUTOFF = "{side}s: {line}% or more."
AXIS_LINE = "The line: {line}%."
SHARE_LINE = "{verdict} — {detail}"
NOT_MEASURABLE = "Not enough to measure."
SESSION_SUMMARY = "{total} sessions you typed in, last {days} days, scored on this laptop."
REPORT_INTEGRITY = "persona {version} · report {digest}"
PNG_SAVED = "PNG: {path}"
PNG_MISSING = "No PNG saved. The SVG is still available."
PNG_SYMLINK = "The standard card asset must not be a symbolic link."
HTML_SAVED = "HTML: {path}"
INVALID_SHARES = "Invalid saved Persona shares. Run Persona again."
INVALID_COUNTS = "Invalid saved Persona session counts. Run Persona again."
INVALID_TYPE = "The saved Persona type does not match its scores. Run Persona again."
INVALID_MIDTURN = "Invalid saved Persona calibration. Run Persona again."
INVALID_SCORES = "Scores must be four integers from 0 to 100; only Controller may be null."
UNKNOWN_INSTRUMENT = "Unknown Persona instrument or source."
INVALID_INSTRUMENT = "Invalid instrument type"
INVALID_THEME = "Invalid card theme"
SCALES_DESCRIPTION = " Scales: {scales}."
SCALE_DESCRIPTION = "{left} to {right}"
NO_CONTROLLER_EVIDENCE = " No Controller or Free spirit evidence."

PREVIEW_RECEIPT = "Preview receipt: {code}"
MIDTURN_NOTE = ("Stepped in or typed while the agent worked: {percent}% of multi-message sessions "
                "(stored to set a future line, never shown on your card).")
MIDTURN_UNMEASURABLE = "Stepped in or typed while the agent worked: not enough to measure (no multi-message sessions)."
PREVIEW_HEADER = "Exactly these card fields will be sent to {site}:"
PUBLISH_DECLINED = "Nothing published. The fallback link and saved PNG are still available."
PREVIEW_MISSING = "No saved publication preview. Preview the fields and ask for confirmation again."
PREVIEW_CHANGED = "Publication preview expired or changed. Preview the new fields and ask for confirmation again."
APPROVAL_NOT_SAVED = " Preview and approve again before retrying; the approval could not be saved."
PUBLISHED_UNFINALIZED = ("The card was published, but its receipt could not be finalized. "
                         "The deletion receipt is still saved. Run: {command}")
PUBLISHED = "Published card: {url}"
REMOVE_WITH = "Remove it with: {command}"
NO_PUBLICATION = "No saved publication found."
NO_DELETION_RECEIPT = "No saved deletion receipt exists for publication ID {identifier}."
DELETION_RECEIPT_UNREADABLE = "Could not read the deletion receipt."
REMOVED_RECEIPT_UNCLEARED = "The published card is gone, but the local deletion receipt could not be removed."
LAST_CARD_MISSING = "No card was found for the last publication. Nothing else was removed."
REMOVE_EARLIER = "To remove an earlier card, run: {command}"
PENDING_CLEARED = "Cleared a pending publication receipt: no card was found."
PENDING_REMOVED = "Removed pending publication."
REMOVED = "Removed published card: {url}"
DIFFERENT_CARD = "That published link is for a different card. Publish this card or use the fallback link."
USE_FALLBACK = "Using the fallback link and saved PNG instead."

INVALID_PUBLICATION_ID = "Invalid publication ID."
POST_TEXT = "I'm the {emoji} {instrument}: {description} Which instrument are you?"
ORCHESTRA_X_HANDLE = "orchestradotai"
SHARE_HASHTAG = "whatinstrumentareyou"
X_ATTRIBUTION = "via @{handle}"
HASHTAG = "#{tag}"
LINKEDIN_TAG_NOTE = "You can tag Orchestra in the LinkedIn editor if you like."
INVALID_DESTINATION = "Choose x or linkedin."
CLIPBOARD_MAC = "Image clipboard sharing needs macOS; attach the saved PNG yourself."
STANDARD_COPIED = "Standard card PNG copied to the clipboard. Press Cmd+V in your editor to attach it."
PNG_ATTACHMENT = "Standard PNG for manual attachment: {path}"
NO_BROWSER = "No browser opened."
LINKEDIN_TEXT_COPIED = "Post text copied to the clipboard; paste it into LinkedIn."
SHARE_LINK = "Share link: {url}"
EDITOR_URL = "Post editor URL: {url}"
EDITOR_PNG_COPIED = "Card PNG copied to the clipboard. Press Cmd+V in the post editor to attach it."

RECEIPT_SAVED = " The deletion receipt is still saved."
PROFILE_LENGTH = "Name and location must each be at most 40 characters."
PROFILE_PLAIN = "Name and location must be plain text without URLs or markup."
NO_HTTP = "no HTTP response"
HTTP_STATUS = "HTTP {status}"
PUBLISH_UNCERTAIN = ("Could not confirm publication ({detail}). Your card may already be public. Do not publish it again.\n"
                     "Run `uvx usagectl@{version} persona unpublish` to remove it using the saved receipt.")
RETRY_LATER = "later"
RETRY_MINUTE = "in {minutes} minute"
RETRY_MINUTES = "in {minutes} minutes"
RATE_LIMITED = "Too many cards were published from this network in the last hour. Try again {wait}. (HTTP 429)"
CHECK_PREVIEW = "Check the previewed fields, then preview and approve again."
RETRY_PREVIEW = "Keep your saved PNG and try again later with a new preview."
PUBLISH_HTTP_ERROR = "Could not publish this card (HTTP {status}). {action}"
URL_INVALID = "The saved publication URL is invalid."
URL_HTTPS = "The saved publication URL must use HTTPS."
URL_USER = "The saved publication URL must not include user information."
URL_HOST = "The saved publication URL must include a host."
URL_PORT = "The saved publication URL has an invalid port."
RECEIPT_INVALID = "Invalid deletion receipt."
REQUEST_ID_INVALID = "Invalid saved publication request ID."
TOKEN_INVALID = "Invalid saved deletion token."
REMOVAL_UNCONFIRMED = "Could not confirm removal from the publication site."
REMOVAL_HTTP_ERROR = "Could not remove the published card (HTTP {status})."
NO_PENDING_CARD = "No card found for this publication request yet."
RETRY_PENDING_REMOVAL = " Try unpublish again later."
REMOVAL_OFFLINE = "Could not confirm removal. The deletion receipt is still saved; try unpublish again when online."

WALKTHROUGH_INTRO = "Persona walkthrough · made-up sessions, no files or network needed"
WALKTHROUGH_SCAN = "[Simulated scan]"
WALKTHROUGH_PERSON = "You: {answer}"
WALKTHROUGH_PREVIEW = "[Example publication preview; nothing is sent]"
WALKTHROUGH_LINK = "[Simulated publication]"
WALKTHROUGH_EDITOR = "[Simulated {editor} editor; no browser is opened]"
WALKTHROUGH_PNG = "[The chat shows the PNG card, or the HTML report if it can render HTML.]"
WALKTHROUGH_ORCA = "[Orca or another chat that only shows final replies]"
WALKTHROUGH_TURN_END = "[End of reply; the result is visible. No question dialog was opened.]"
WALKTHROUGH_TERMINAL = "[In Claude Code or Codex terminals, the result is already visible above the dialog:]"
WALKTHROUGH_ORCA_PREVIEW = "[In Orca, show this preview and its confirmation options together in a final reply.]"
WALKTHROUGH_NOTICE = "[If you ask what Persona reads]"
WALKTHROUGH_GALLERY = "All 16 instruments"

INSTRUMENTS = {
    "BDCS": ("Snare Drum", "Sets a crisp, steady beat and keeps every agent marching in step."),
    "BDCM": ("Piano", "Holds the whole score in mind and plays every part with care."),
    "BDFS": ("Bongos", "Light hands and quick rhythms: tosses out ideas and keeps the groove."),
    "BDFM": ("Drum Kit", "Four limbs, many agents, one long groove that never drops a beat."),
    "BPCS": ("Violin", "Close to the work, small precise strokes, every note placed by hand."),
    "BPCM": ("Cello", "Long, patient bows with the agent until the tone is exactly right."),
    "BPFS": ("Electric Guitar", "Fast riffs and quick takes: ships the track, then on to the next."),
    "BPFM": ("Bass Guitar", "Locks in with the agent and holds the groove steady for hours."),
    "EDCS": ("Trombone", "Slides through the options until it lands on exactly the right note."),
    "EDCM": ("French Horn", "Long, careful investigations with a warm tone and a steady method."),
    "EDFS": ("Trumpet", "Sends out a bright, quick call and acts on what comes back."),
    "EDFM": ("Tuba", "Big, deep explorations that carry far and give everyone solid ground."),
    "EPCS": ("Saxophone", "Trades phrases with the agent, call and response, until the idea sings."),
    "EPCM": ("Clarinet", "Long, thoughtful lines that turn hard questions into real understanding."),
    "EPFS": ("Harmonica", "Pocket-sized questions and quick bursts of ideas, wherever curiosity strikes."),
    "EPFM": ("Flute", "Long, airy lines that wander freely and give big ideas room to grow."),
}
