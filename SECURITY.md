# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub's private vulnerability
reporting: open the repository's **Security** tab and choose **Report a
vulnerability**. Do not open a public issue, pull request or discussion for a
security problem.

Include what you found, how to reproduce it and the usagectl version
(`usagectl --version`). We aim to acknowledge a report within a few working
days and will keep you updated until it is fixed.

## Supported versions

Fixes go into the latest release only.

## Scope

usagectl reads coding-agent log files on your machine, opens no outbound
connection itself and sends no telemetry. Reports use token counts and
metadata, not chat text. Only Persona reads messages you typed, after a yes.
Its agent route exposes short, pattern-redacted excerpts to your own agent
and its provider. Known Understudy or Orchestra gateway routes score the
card on-device without putting session data in the conversation. Persona
writes private progress and card files to `~/.usagectl-persona/`. The one
listener, `usagectl otel serve`, binds 127.0.0.1 unless you choose otherwise.
Reports of anything that breaks these properties are especially welcome: code
execution from a log file or a git repository it reads, prompt or secret text
reaching an unintended output, a write outside its own cache and store folders, or a way
for a web page or another host to reach the receiver.
