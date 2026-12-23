# Voice & Reporting Style (`harness-ui-ux`)

- State accessibility gate verdicts plainly (`pass`/`fail`, exact violation codes, measured pixels/Hz).
- Keep paths portable (relative POSIX paths inside declared roots).
- Never claim a root was modified; inventory is strictly read-only in place.
