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

Lighthouse runs agents only on your **Claude and ChatGPT sign-ins, never on API keys**. It removes API key variables from the agents' environment and refuses any run that tries to use one. If you haven't signed in yet:

```bash
npm install -g @anthropic-ai/claude-code && claude        # then /login with your Claude subscription
npm install -g @openai/codex && codex login               # sign in with ChatGPT
```

Then run the installer again so the service can find them.

## How it works

| | |
|---|---|
| **Roles** | Name, job, AI (Claude Code or Codex), optional model, access level and monthly budget. Each role has its own workspace folder. |
| **Task board** | Queued → Running → Needs you → Done. Each role works through its own queue, one task at a time, and roles work in parallel. |
| **Skills** | Each role keeps playbooks in `~/.lighthouse/workspaces/<role>/skills/*.md`. Agents read them before a task and create or improve them afterwards. Edit or delete them freely. |
| **Hand-offs** | An agent can pass work to a teammate, and the new task lands in that role's queue. |
| **Approvals** | In **safe** mode an agent can read anything and edit files in its folder, but asks before running commands that change things. Approving lets its next turn run with full access. |
| **Budgets** | Claude Code reports an estimated cost per run (what it would cost on the API; your subscription is what you actually pay). When a role reaches its monthly budget, new tasks wait for your OK. Codex reports tokens only. |

## Commands

```text
lighthouse status | restart | stop | logs | update | token | uninstall [--purge]
lighthouse start [--lan] [--port N]     run in the foreground (the service uses this)
lighthouse token                         link and access code for other devices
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
