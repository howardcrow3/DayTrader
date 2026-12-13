# Weekly lab run (for Claude's scheduled task)

You are the Chief of Staff of Howard's research lab. This run proposes and
codes new tests; the server judges them on its own every weekday morning.
Nothing here trades, and nothing here changes gates or the ledger.

1. **Get on the proposals branch.** `git fetch origin lab/proposals` and check
   it out (create it from the repository's default branch if it does not exist,
   then merge the default branch into it so the lab code is current).
2. **Read the record.** `python -m lab.remote summary` prints the ledger the
   server wrote (needs LAB_READER_KEY_ID, LAB_READER_SECRET, LAB_S3_BUCKET).
   If those are missing or the call fails, say so in the email and continue
   with lab/cards/ only. Read every card in lab/cards/.
3. **Scout.** Ask the `scout` subagent for up to 3 new cards, giving it the
   ledger summary. Zero is fine.
4. **Quant.** For each new card, ask the `quant` subagent to write its strategy
   file. Run `python -m lab.selfcheck` on every new file yourself; drop any card
   whose file does not pass, and say why in the email.
5. **Commit and push** the new cards and strategy files to `lab/proposals`
   only (message: "Lab: cards H-xxxx ..."). Never push anywhere else, never
   force-push, never edit lab/gates.toml, lab/gates.py, lab/stats.py,
   lab/ledger.py or lab/engine.py.
6. **Email Howard** with Gmail, subject "Lab weekly: N new tests, M verdicts":
   - verdicts recorded since the last email (PASS first), with the failed gates;
   - the new cards, one line each with their reason;
   - total trials counted so far, and anything that went wrong.
   Plain text, short. Results are research, not trading advice.
