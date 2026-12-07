# Scheduled four-game daily batch

This is the supervised entry point for the **05:00 Asia/Shanghai** recurring job:
**明日方舟 MuMu #0 → 少女前线2 MuMu #1 → 终末地 CloudWeb → 蓝色星原 CloudShell**.
It does not replace the per-game MAA adapters or send chat messages. Use the same
explicit existing `MAA_RUNTIME_ROOT` and reviewed local `MAA_CONFIG_DIR` throughout.
The ordered route and maximum three attempts are in `config.example/scheduled-daily.json`.

## Route selection and serial handoff

1. Start with `python -X utf8 scripts/scheduled_daily.py next`. Run the single
   returned game plan, with its usual live evidence and authorization. An
   existing dedicated client can be reused after its normal readiness check.
   `preflight` is an optional preview of the same selection and does not reserve
   a game. The batch does not close other clients before selecting a game.
2. MuMu checks its configured instance and serial, using ADB for a running
   Android guest. Each cloud game checks its own CloudShell and needs a readable
   client frame to reuse it. Opening a new cloud window requires an active user
   desktop. A cloud game that cannot proceed is listed in `waiting` while the
   batch checks the other games. Reconcile existing game receipts before acting
   on a reselected game. STOP and active automation workers still take precedence.
3. If `next` returns `waiting` with no eligible game, run
   `python -X utf8 scripts/scheduled_daily.py wait` in the same runtime. It polls
   for a ready route, releases the batch lock between checks, and stops on STOP
   or at the game-day boundary. Desktop readiness checks do not consume gameplay
   attempts. If the waiting process itself is in a different user session,
   rerun `next` from the restored desktop with the same runtime and config.
4. Capture progress, remaining resource and reward dispositions before exiting.
   Use the selected game's verified cleanup. To close a reviewed idle client,
   use its own receipt and call
   `python -X utf8 scripts/scheduled_daily.py close-idle --game GAME --receipt REVIEW --reviewed-idle --execute`.
   For MuMu use the sealed `mumu_guest.py` probe from the same focused game and VM.
   For a cloud adapter use its current idle screenshot PNG. Endfield uses the
   existing CloudWeb close. Blue uses its exact CloudShell window. An active
   battle, user interaction, pending transaction or rare sighting must be
   reconciled under the target adapter's own rules before cleanup.
5. When the selected client exit is verified, use
   `python -X utf8 scripts/scheduled_daily.py record --game GAME --receipt REPORT --execute`
   with the local review JSON below. Deliver the report, then acknowledge it
   with `python -X utf8 scripts/scheduled_daily.py reported --game GAME --execute`.
   `next` and `wait` return a pending report before selecting another game.
   Each recorded game is excluded from further selection that game day, even
   when an earlier game was deferred. `status` reads the current journal.

Apply existing resource limits and the three-attempt limit to gameplay. Resolve
ambiguous results before retrying. The Blue manual checklist includes overworld
egg hunting. Record coverage, gaps and confirmed pickups, and report unchecked
areas as pending. See [the offline egg route checklist](AZUR-EGG-ROUTE.md).

## Review example

Use real in-game evidence: native MAA business-state receipts and current
screenshots. A successful process exit or generic callback is not an in-game
reward receipt. The coordinator validates freshness, shared runtime containment,
proof hashes, and the report contract; it does not OCR or certify the
supervisor's interpretation of arbitrary review artifacts. Never report an
unmeasured value as 0. Use `null` for unknown remaining stamina and
`unknown` for unobserved reward status, omitting that field's evidence.
For a verified X/Y reading, supply both remaining and max; omit max if the current capacity was not readable.
An incomplete reward tier, an unknown result, or unverified stamina cannot be
recorded as a complete daily. Run receipts stay local.

```json
{
  "schema": 1,
  "game": "gf2",
  "game_day": "2026-12-05",
  "reviewed_at": "2026-12-05T05:56:00+08:00",
  "attempts": 1,
  "status": "partial",
  "actions": ["领取邮件", "自主循环结算"],
  "progress": "意趣事件下一档未解锁；日常活跃已领齐",
  "progress_evidence": "evidence/gf2-cycle.json",
  "stamina": {"remaining": 18, "max": 240, "unit": "情报值", "evidence": "evidence/gf2-stamina.png"},
  "activity_rewards": {
    "status": "claimed_all",
    "detail": "80/80，奖励已逐档核实",
    "evidence": "evidence/gf2-daily-active.png"
  }
}
```

Offline tests: `python -m unittest discover -s tests -p test_scheduled_daily.py -v`.
