<p align="center"><img src="lighthouse/web/favicon.svg" width="96" alt=""></p>

<h1 align="center">Lighthouse</h1>

**A small team of AI agents that learn on the job, run from your browser.**

Give each role a job, an AI (Claude Code or Codex) and a monthly budget. Drop tasks on the board. Agents do the
work in their own folder, hand tasks to each other, stop and ask you before anything risky, and write down what
worked as **skills** they reuse and improve next time.

## Install

Linux with Python 3.10+ and git (on Debian/Ubuntu the installer can add them):

```bash
curl -fsSL https://raw.githubusercontent.com/Aber-28/Lighthouse/main/install.sh | bash
```

It runs as a service that starts by itself and restarts if it stops. At the end the installer prints a link like
`http://192.168.1.20:7788/?token=…`. Open it from **any browser on your network** (laptop, phone, tablet). Each
device signs in once with that access code and stays signed in. Run `lighthouse token` to see the link again.

- Only this computer, not the network: `curl -fsSL …/install.sh | bash -s -- --local`
- Run the same line again to update, or use `lighthouse update`.
- For access from outside your home, put it behind a reverse proxy with HTTPS (for example Nginx Proxy Manager) or a VPN. Don't forward the port straight to the internet.

Lighthouse runs agents only on your **Claude and ChatGPT sign-ins, never on API keys**. It removes API key
variables from the agents' environment and refuses any run that tries to use one. Click Claude Code or Codex
in the top bar to install it (for your user only, no sudo) and sign in from any device.

To remove everything and start again: `curl -fsSL https://raw.githubusercontent.com/Aber-28/Lighthouse/main/uninstall.sh | bash`


## First run

Open Lighthouse and a short setup wizard walks you through it:

1. **Account**: the username and password you'll use to sign in from other devices.
2. **Your AI**: install Claude Code and/or Codex and sign in with your own subscription, all from the page.
3. **Agent names**: pick as many themes as you like (Marvel, DC, Star Wars, Star Trek, The Lord of the Rings,
   Harry Potter, Pixar, anime, video games, myths, scientists, space, music and more) and up to three of your
   own. Every agent gets a name that fits its job.
4. **Look**: six themes: Harbour, Night Watch, Comic, Terminal, Synthwave and Paper.
5. **Team**: start with a Lead plus three helpers, or just the Lead, who hires people as your goals need them.

Change any of it later under Settings (the gear icon).

## How it works

| | |
|---|---|
| **Goals and the Lead** | Give the Lead a goal. It makes a plan, hands parts to teammates, and proposes hires when nobody fits. You approve every hire. |
| **Agents** | Each has a name, a job title, an AI (Claude Code or Codex), an access level and an optional budget. Click an agent to rename it (or pick from suggested names), edit its **profile**, and see or add its **skills**. |
| **Profiles** | Lighthouse writes a short profile for every agent (who they are, what they do, how they work, what they never do without asking). Edit it, and add your own instructions that the agent always follows. |
| **Access** | A slider for the whole team, and one per agent (or "same as the team"): **Supervised** can only look and you approve every change; **Cautious** does normal work and small scripts but asks before destructive steps or big changes; **Autonomous** asks only before destructive steps. |
| **Plain English** | Agents report back in plain, simple English. Technical details stay folded away unless you open them. |
| **Skills** | Agents keep playbooks in `~/.lighthouse/workspaces/role-<id>/skills/*.md`. They read them before a task and create or improve them afterwards. |
| **Handover** | Agents keep a handover note per task. If Claude hits its usage limit or loses its sign-in, Codex picks up from the note (and the other way round). Short hiccups are retried automatically. |
| **Review** | Agents marked "reviewed" work on their own git branch. A teammate checks the work and sends it back if needed (up to two rounds), then you choose whether to add it to the main version. |
| **Vault (the Dungeon Keeper)** | Passwords, tokens and keys, encrypted on your server (AES-256 via OpenSSL). The Keeper is part of Lighthouse, not an AI: agents never see a value. It goes into their commands as an environment variable, and is blanked out of anything they write. Per secret and agent: no access, ask me, or always. Every use is logged. Unlocks by itself, or with a passphrase after each restart. |
| **Approvals** | When an agent asks, approving lets its next turn do what it asked. Cautious and Autonomous are guided by the agent's instructions; Supervised is also enforced by the AI tool itself (read-only until you approve). |
| **Budgets** | Claude Code reports an estimated cost per run (what it would cost on the API; you pay your subscription). When an agent reaches its monthly budget, new tasks wait for your OK. |

## Commands

```text
lighthouse status | restart | stop | logs | update | token | uninstall [--purge]
lighthouse start [--lan] [--port N]     run in the foreground (the service uses this)
lighthouse token                         link and access code for other devices
lighthouse password                      set the username and password (if you forget it)
```

Data lives in `~/.lighthouse` (a SQLite database and the role workspaces).

## Safety

- Other devices need the access code; it is kept in `~/.lighthouse/token` (delete the file and restart to change it).
  Traffic on your network is plain HTTP, so use a reverse proxy with HTTPS if you don't trust the network.
- Agents can run commands as your user. Roles set to full access do so without asking. Try it on a machine or VM you're happy to experiment on.

## Development

Pure Python standard library: no dependencies, no build step.

```bash
python3 -m unittest discover tests           # tests with a pretend AI
LIGHTHOUSE_MOCK=1 LIGHTHOUSE_HOME=/tmp/lh bin/lighthouse start   # try the UI without using real AI
```

```text
lighthouse/engine.py     task loop, prompts, skills, hand-offs, approvals, budgets
lighthouse/providers.py  Claude Code and Codex runners (plus a mock)
lighthouse/store.py      SQLite: roles, tasks, activity log
lighthouse/server.py     web server and JSON API
lighthouse/web/          the page (vanilla JS)
install.sh               one-line installer and systemd user service
```
