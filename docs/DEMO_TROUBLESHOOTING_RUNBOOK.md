# OCI Pilot emergency card · presenter only

Run on hms-pilot-vnic over SSH. First set `U=https://hms-demo-pilot.duckdns.org` and `H=http://127.0.0.1:8000/health`. Never open public access, turn off TLS, share tokens or replay a financial write after a timeout. Check the receipt or token first.

| Symptom | One-line diagnostic | Recovery |
| --- | --- | --- |
| Service down / 502 | `systemctl is-active hms-pilot nginx && curl -fsS "$H"` | `sudo systemctl restart hms-pilot && sudo nginx -t && sudo systemctl reload nginx` once. Roll back on persistent release failure. |
| Database pool saturated | `sudo journalctl -u hms-pilot --since=-5min --no-pager \| grep -Eic 'pool limit|too many connections|QueuePool|MaxClients'` | Pause load. Check the Pilot Supabase dashboard, resume only if paused. After recovery use `sudo systemctl restart hms-pilot` to recycle local connections. |
| Redis unavailable | `curl -fsS "$H" \| python3 -c 'import json,sys; print(json.load(sys.stdin).get("redis"))'` | `sudo systemctl is-failed --quiet redis-server && sudo systemctl restart redis-server` for local service only. For hosted Redis check provider health. Never flush sessions. |
| Idle for 15 minutes | `curl -fsS "$H"` then inspect /auth/me in browser Network | Sign in again through the right portal in the same profile. Reopen the existing visit. A second login with the same identity replaces the earlier session. |
| Doctor or slots missing | `TZ=Asia/Kolkata date '+%F %A %R'` | Admin → Doctors & Staff → Appointment eligibility & schedules. Verify department and doctor, active tariff, weekday, capacity and leave. Select a future slot or use a walk-in. |
| Cookie / CORS error | `curl -sS -o /dev/null -w '%{http_code}' -H "Origin: $U" "$U/api/v1/auth/me"` from allowed PC, expect signed-out 401 | Use one HTTPS origin in a clean profile. Hard refresh. Do not disable cookie protection. |
| Blocked PDF | `sudo nginx -t` and inspect Network for HTTP 200 and application/pdf | Allow downloads on Pilot, reopen the existing signed record or paid invoice and download once. Never sign or collect again. |
| Cold start / timeout | `curl --retry 3 --retry-connrefused --max-time 8 -fsS -w '%{time_total}s' "$H"` | `curl -fsS --resolve hms-demo-pilot.duckdns.org:443:127.0.0.1 "$U/health"` then check source /32 in OCI and VM if local only succeeds. Preserve all reviewer rules. |

**Application rollback on the Pilot VM** · `sudo /opt/hms-pilot/rollback/v1.0.0-demo/rollback.sh`. Recheck HTTPS and reload the client. This switches both application paths without restoring a database over newer records. The 60-second target is a goal until measured.

**Private access** · On the provisioning Windows account use `$cards = Import-Clixml "$env:LOCALAPPDATA\HMS-Demo-v1-private.xml"`. Use `$cards.Keys` to select a role. With screen sharing stopped, use `$cards['sharma'].UserName` and `$cards['sharma'].GetNetworkCredential().Password` privately, then close the session. Hand each tester only their own credential via a secure channel. Keep this card and the encrypted file private.
