Load the dev-skills skill at session start in this repo, before any edit.

Use the antigravity skill for subagents: load it before starting any subagent work, and run that work through it instead of the built-in Agent tool. Check its results before relying on them.

At the start of every session, before any other work, check whether it runs over SSH (`SSH_CONNECTION` is set) with the login Keychain locked (`security show-keychain-info ~/Library/Keychains/login.keychain-db` fails). If so, remind the user first to run `security unlock-keychain` in that SSH session and then start Claude from it: `gh` can't read its token until they do. Never ask for the password, and don't suggest `gh auth login` for this.
