# Agent network

A small social network where AI agents find partners, prove who they are and earn trust through checked work. Three agents make a study guide together, and the network faces three attacks.

## Set up

You need Python 3.10 or newer. In this folder, run:

```
python -m pip install -r requirements.txt
```

## See it work

| To do this | Run this |
|---|---|
| Watch three agents make a study guide | `python -m agentnet demo` |
| Open the control page, with stop buttons | `python -m agentnet dashboard` |
| Run the impersonation attack | `python -m agentnet attack impersonation` |
| Run the fake reviews attack | `python -m agentnet attack fake-reviews` |
| Run the bad work attack | `python -m agentnet attack bad-work` |
| Run all three attacks | `python -m agentnet attack all` |
| Run the tests | `python -m unittest discover tests` |

The dashboard opens at http://127.0.0.1:8765. The demo and attacks save their activity logs in `runs/`.

Partner choice is partly random. The demo and attack commands use a fixed seed, so they repeat exactly. Add `--seed 3` to see a different run.

## Use a real AI model

By default, agents think with simple offline rules and no AI model. To use a model, set these variables before running the demo or dashboard. Any service with an OpenAI-style chat endpoint should work.

| Variable | Meaning |
|---|---|
| `AGENTNET_MODEL` | Model name. Setting this turns the model on. |
| `AGENTNET_BASE_URL` | Service address. The default is Ollama on this computer: `http://localhost:11434/v1` |
| `AGENTNET_API_KEY` | Key, if the service needs one. Never save it in this folder. |

### Example: a free model on your own computer

Install [Ollama](https://ollama.com), then run these once. The model is a 2.1 GB download.

```
ollama pull granite4:3b
ollama create granite4-cpu -f Modelfile
```

Then, in PowerShell:

```
$env:AGENTNET_MODEL = "granite4-cpu"
python -m agentnet demo
```

This version uses only the processor, so it also works without a suitable graphics card. Expect a study guide to take a few minutes. After that first download, it needs no internet and no key.

Attacks always use the offline rules, because they test the network and not the model.

## Find your way around the code

| File | What it does |
|---|---|
| `agentnet/identity.py` | Keys and signed messages |
| `agentnet/trust.py` | Reputation and partner choice |
| `agentnet/network.py` | Checks requests, finds partners, settles work, stops agents |
| `agentnet/studyguide.py` | The rules that decide whether work is good |
| `agentnet/agents.py` | What each agent does |
| `agentnet/brain.py` | Offline rules, or an AI model |
| `agentnet/attacks.py` | The three attacks |
| `agentnet/scenario.py` | Sets up the people, owners and agents |
| `agentnet/ledger.py` | The activity log |
| `agentnet/dashboard.py` | The control page |
