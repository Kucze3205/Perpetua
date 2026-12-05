---
status: accepted
---

# A session provider chosen at the start; one native CLI to the end of the session

A session starts on the native CLI of one session provider and runs on it to its end. The engine reaches an agent CLI
only through the session provider extension point (`session_provider.py`): the provider checks its credential, installs
its CLI on the session's machine, runs the whole session on it and returns the result in one shape for every provider
(cause, usage limit and its reset time, token usage, the Session timeline from which the `stream` artifact and the
Session summary are made); its own probe alone confirms a usage limit. Claude is the only provider in the box. Only the
owner adds a provider, in the engine zone: its code and its credential stay out of the Policymaker's reach, like the
secret pool. The Policymaker only picks an existing provider (#459: a model alias is provider + model).

Different sessions of a loop may run on different providers; whether the session after a limit waits for the reset or
goes to another provider is the loop's policy. One session never changes provider and never resumes its conversation: a
session the limit stopped parks and starts afresh on the same provider after the reset, as before (on the same branch,
with its report).

We rejected the routed mode of the ConnectWithLabview fork for `main` (#406): its own tool broker, per-turn provider
adapters and checkpoints let a session change provider mid-conversation. The prompt cache lives 5 minutes to 1 hour and a
limit resets after hours, so a resumed conversation reads its whole history as fresh input: the switch saves nothing a
fresh start does not, and the broker would be a second implementation of every native tool to maintain. That fork moves
to this shape at its next engine update (#467).
