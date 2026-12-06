# Scheduled four-game daily batch

This is the supervised entry point for the **05:00 Asia/Shanghai** recurring job:
**明日方舟 MuMu #0 → 少女前线2 MuMu #1 → 终末地 CloudWeb → 蓝色星原 CloudShell**.
It does not replace the per-game MAA adapters or send chat messages. Use the same
explicit existing `MAA_RUNTIME_ROOT` and reviewed local `MAA_CONFIG_DIR` throughout.
The ordered route and maximum three attempts are in `config.example/scheduled-daily.json`.

## Preflight and serial handoff

1. Run `python -X utf8 scripts/scheduled_daily.py preflight`. It checks the
   verified Windows desktop inventory and both dedicated MuMu instances. A PID,
   isolated shell, or unknown desktop cannot establish a clear handoff.
2. If occupied, inspect only the known target. Do not interrupt a battle,
   current user interaction, a worker, a pending transaction, or a Blue rare
   sighting. Review a fresh idle capture and dispatch a precise close:
   `python -X utf8 scripts/scheduled_daily.py close-idle --game GAME --receipt REVIEW --reviewed-idle --execute`.
   For MuMu use the sealed `mumu_guest.py` probe from the same focused game and VM;
   for a cloud adapter use its current idle screenshot PNG. Endfield uses the
   existing CloudWeb close; Blue uses its own exact CloudShell window. If needed,
   close the other occupied targets first. Native PC instances, shared browser
   windows, uncertain state and other workers are not force-closed. Restore or
   hand off those blockers explicitly. Idle MaaEnd/launcher need not be killed.
3. Recheck and run `python -X utf8 scripts/scheduled_daily.py next`. Execute only
   the named game's plan and existing game-specific steps. Keep natural resource
   and spending constraints. Reconcile ambiguous results before retrying: the
   three-attempt limit is not permission to repeat a possibly accepted action.
   If safe attempts are exhausted, use a blocked report. If its game cannot be
   closed and verified, report the handoff blocker; do not start the next game.
   Blue's separate manual checklist includes overworld egg hunting. Record the
   checked areas, gaps, and confirmed pickups from manual play; without evidence,
   report it as pending. See [the offline egg route checklist](AZUR-EGG-ROUTE.md).
   It does not start a separate session or run a scan script.
4. Capture the final progress, remaining resource, and reward dispositions
   **before exiting**. For a complete run, prefer the game's verified cleanup.
   For reviewed idle partial or blocked runs, use the narrow cleanup above.
   Verify all managed titles are closed before recording.
5. Create a local review JSON (below), citing real receipts/screenshots from the
   current batch. Run `python -X utf8 scripts/scheduled_daily.py record --game GAME --receipt REPORT --execute`,
   and send the returned Chinese report in the conversation immediately. Once
   sending succeeds run `python -X utf8 scripts/scheduled_daily.py reported --game GAME --execute`.
   A pending report is re-shown by `next`; do not run it again or relaunch that
   game. After sending the fourth report and acknowledging it, `next` is done.
   `status` reads the current game-day journal without launching anything.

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
