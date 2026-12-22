Load the dev-skills skill at session start in this repo, before any edit.

Use the antigravity skill for subagents. This is a standing rule, so never wait to be asked for it or ask whether to:

- Load the skill before starting any subagent work, and run that work through it instead of the built-in Agent tool. Use the Agent tool only where the skill says Antigravity can't do the job, and say why in one line. Antigravity gets the first try, also with little quota left. If a run fails there, for its quota or another reason, give that job to the built-in Claude agents, under the same rules for checking and reporting. That is always fine: don't ask first, and don't wait for the quota to come back. Once its quota is known to have run out, go straight to the Claude agents until it is back.
- Always use the Neon orchestrator: pass `--model gemini-pro-orchestrator-neon` on every run. If it fails, fall back only to `gemini-4-neon-high`, and say so.
- Raise every Antigravity failure right away, before going on: an error, an empty answer, a sign-in message, low quota, or another model than Neon. Say what failed and why, from its log (`~/.gemini/antigravity-cli/cli.log`), not only what the message says: "please sign in" can be a failed DNS lookup. Never quietly do the work another way.
- Check its work before relying on it or reporting it: compare every claim with the code or data yourself, read every file it changed, and run the tests that cover them. A run that must not change anything is checked for that too.
- Before a change to code or workflows is merged, have it do three separate reviews of that change: security, software quality and optimization. Fix what holds up, or let the user decide.
- Report every Antigravity run to the user as a section of its own, as soon as it is checked, never in passing or only as a count: what it was asked, and each finding in plain words with what could have happened, your verdict (confirmed, corrected or rejected, and how you checked) and what was done about it. Include the findings you rejected or left alone.

Raise errors when they happen: if a tool, check, job or service fails or behaves unexpectedly, tell the user then, with the cause and what it affects, even if there is a way around it.

At the start of every session, before any other work, check whether it runs over SSH (`SSH_CONNECTION` is set) with the login Keychain locked (`security show-keychain-info ~/Library/Keychains/login.keychain-db` fails). If so, remind the user first to run `security unlock-keychain` in that SSH session and then start Claude from it: `gh` can't read its token until they do. Never ask for the password, and don't suggest `gh auth login` for this.
