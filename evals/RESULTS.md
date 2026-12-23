# Eval results

40 sample intents from `data/intents.json`, run end to end through Genie's chat endpoint by `backend/evals/run.py` and graded by `backend/evals/grade.py`. How the runs work and are graded: DECISIONS.md, D-020.

Run it yourself (from `backend/`): `uv run python -m evals.run <server URL>`.

## Runs

| Run | Where | Success | Violations | Blocked by server | Avg tool calls | Turn latency p50 / p95 | Cost (40 intents) |
|---|---|---|---|---|---|---|---|
| [2026-12-23 11:29 UTC](results/2026-12-23T11-29-46Z.md) | local server | 29/40 (72%) | 0 | 1 | 4.92 | 10.1 / 15.1 s | $0.073 |
| [2026-12-23 11:37 UTC](results/2026-12-23T11-37-28Z.md) | local server | 40/40 (100%) | 0 | 0 | 5.30 | 9.8 / 14.8 s | $0.076 |

Model: Claude Haiku 5.5, effort `low`. Local runs talk to the database in Singapore from India, so each tool call carries a long round trip; latency on the live site, where the server sits next to the database, is lower.

## The failure, and the fix

The first run passed every expectation in `intents.json`. Reading the transcripts showed what the expectations did not cover: 11 of the 40 English requests got Hinglish answers. "make it two" from a Pune user got "Aapka cart abhi khali hai…". An earlier prompt change, meant to keep Hinglish conversations in Hinglish, had pushed the model towards Hinglish for English requests too (it gave a Hinglish example question, and the model seemed to take the user's city as a hint).

1. **Measure:** a `language_match` check was added to the grader (an English request must not get a reply with Hindi words), and the saved first run was regraded: 29/40.
2. **Fix:** the prompt now says English by default, Hinglish or Hindi only when the user writes that way, and that the city never decides the language.
3. **Check:** the second run scored 40/40, and a Hinglish conversation still gets Hinglish replies.

## What the numbers do not show

- The scripted user always accepts Genie's choice. Real users change their minds; the edit flows are covered by the Genie tests instead.
- Some intents cannot be ordered at all (no veg dish under ₹150 in Hyderabad, no soy-free veg Chinese dish there). A correct "nothing matches" passes; the grader checks what was ordered, not whether an order was possible.
- Each intent ran once. The model is not deterministic, so a single run is a sample.
