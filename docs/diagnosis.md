# Diagnosis

The Overview has a **Diagnosis** card (API: `GET /api/v1/diagnosis`) that turns the readings into
"what could be wrong, and what to check". When everything is fine it says *No problems found*.
Otherwise each finding shows:

* what was seen, with the evidence numbers;
* the **possible causes**, most likely first;
* what to check;
* a button to point at the related part of the signal-path scene (and the Channels tab).

Below the findings, **If you call your ISP, tell them...** is a checklist with the exact numbers
(power, SNR, locked channels, errors, restarts, times) and a *Copy* button. It leaves out the WAN
address and anything else identifying.

It is not shown in Home Assistant: use the Signal Quality sensor and the
[blueprints](home-assistant.md#blueprints) there.

## How it decides

* The rules are a table in `src/rdkb_modem_exporter/diagnosis.py`: each rule has a symptom, a ranked
  list of possible causes and what to check, plus one small function that decides whether it applies
  and collects the numbers. Evidence can reorder the causes (for example, low SNR only in the
  600 to 700 MHz range moves "cellular (LTE) ingress" to the top).
* Signal levels use **the same reference bands as the gauges** (`thresholds.py`, listed on the About
  tab). The rules add no signal numbers of their own. The only other numbers are counts used for
  patterns (for example, "at least 3 events, 60 % of them within three hours of the day").
* Wording is always *possible*. The exporter sees what the modem's status page says, never the cable.
  The reference bands are common installer guidance, not your provider's limits.
* Rules that need history (restarts, lock losses, bursts, time-of-day patterns) look at the last
  7 days of events and are skipped when `HISTORY_ENABLED=false`.
* Times of day in patterns use the exporter's local time zone (`TZ`).

## Rules

| Rule | Looks at | Severity |
|---|---|---|
| [`exporter_unreachable`](#exporter-unreachable) | Polls fail with no answer, a timeout or an HTTP error | warn; critical after 15 min or when polling is paused |
| [`exporter_cannot_read`](#exporter-cannot-read) | The modem answers, but login or parsing fails | warn |
| [`data_stale`](#data-stale) | The last reading is older than STALE_AFTER and no failure explains it | warn |
| [`not_registered`](#not-registered) | Registration steps incomplete, or no channel locked on one side | critical |
| [`internet_down`](#internet-down) | The modem reports its Internet status as not active | critical |
| [`partial_loss`](#partial-loss) | Part of the downstream or upstream channels have lost lock | warn |
| [`ds_power_high`](#ds-power-high) | Downstream power above the good range | warn; critical beyond the marginal band |
| [`ds_power_low`](#ds-power-low) | Downstream power below the good range | warn; critical beyond the marginal band |
| [`us_power_high`](#us-power-high) | Upstream power above the good range: the modem is shouting to be heard | warn; critical beyond the marginal band |
| [`us_power_low`](#us-power-low) | Upstream power below the good range | warn; critical beyond the marginal band |
| [`snr_all_low`](#snr-all-low) | SNR below the good range on nearly every downstream channel | warn; critical if any channel is in the bad band |
| [`snr_subset_low`](#snr-subset-low) | SNR below the good range on a subset of downstream channels | warn; critical if any channel is in the bad band |
| [`uncorrectable_clean`](#uncorrectable-clean) | Uncorrectable codewords although power and SNR are in range | warn (marginal ratio) or critical (bad ratio) |
| [`uncorrectable_levels`](#uncorrectable-levels) | Uncorrectable codewords and some power or SNR values out of range | warn or critical like the above |
| [`uncorrectable_bursts`](#uncorrectable-bursts) | Short periods with uncorrectable codewords, calm now | info; warn for 3 or more in 24 h |
| [`lock_loss`](#lock-loss) | Several lock or registration losses without a restart | warn |
| [`modem_restarts`](#modem-restarts) | Uptime went back to zero | info; warn for 2 or more in 7 days |
| [`power_jumps`](#power-jumps) | Power moved by 3 dB or more between two polls | warn |
| [`exporter_flaky`](#exporter-flaky) | Several failed polls in 24 hours, working now | info |

### `exporter_unreachable`

**The exporter cannot reach the modem.** Polls fail with no answer, a timeout or an HTTP error.

Possible causes, most likely first (the order can change with the evidence):

1. The network path between the exporter and the modem may be broken (cable, switch, VLAN, firewall or routing change, Wi-Fi drop).
1. The exporter's container or pod lost its route to the modem (Docker or Kubernetes network, an address that changed, a restarted network plugin).
1. MODEM_URL points at the wrong address or port.
1. The modem itself is restarting, hung or without power.
1. The modem's web page is overloaded or only allows one session at a time and someone else is using it.

What to check:

* Open the modem's address from another device on the same network as the exporter.
* From the exporter's host or container, run curl against MODEM_URL.
* Look at the modem's lights and power; compare with the signal-path card.
* Check whether anything changed on the network around the time the failures started.

### `exporter_cannot_read`

**The exporter cannot read the modem's page.** The modem answers, but login or parsing fails.

Possible causes, most likely first (the order can change with the evidence):

1. The modem's password changed or MODEM_PASSWORD is wrong.
1. The modem locked the login after repeated attempts and needs a few minutes.
1. The modem ended the session (another login, a timeout).
1. A firmware update changed the page and the parser does not recognise it.

What to check:

* Log in to the modem's page by hand with the same user and password.
* Look at the exporter's log for the exact reason.
* If the page looks different after a firmware change, open an issue with a sanitised capture (see docs/fixtures.md).

### `data_stale`

**The readings are old.** The last reading is older than STALE_AFTER and no failure explains it.

Possible causes, most likely first (the order can change with the evidence):

1. The poller is stuck or paused (a slow modem, a long backoff).
1. The exporter was just started and has not finished its first poll.

What to check:

* Look at the System tab for the last poll and its duration.
* Restart the exporter if the poll time does not move.

### `not_registered`

**The modem is not fully registered.** Registration steps incomplete, or no channel locked on one side.

Possible causes, most likely first (the order can change with the evidence):

1. No downstream signal reaches the modem: a disconnected, damaged or unpowered coax line, or a provider outage.
1. The modem hears the provider but is not heard (upstream blocked): a damaged return path, or a provider-side upstream problem.
1. It is still starting up and working through the registration steps.
1. An outage or maintenance in your area.
1. A provisioning or account problem (a new or unregistered modem, a changed account).

What to check:

* Check the coax at the wall and at the modem: finger tight, undamaged, nothing unscrewed or cut.
* Wait a few minutes: registration after a restart takes up to about ten minutes.
* Look at the provider's outage page or app for your address.
* Restart the modem once; if it stays stuck, call the provider with the step it stops at.

### `internet_down`

**The Internet connection is down.** The modem reports its Internet status as not active.

Possible causes, most likely first (the order can change with the evidence):

1. The modem has not finished registering.
1. A provider outage or maintenance beyond the modem.
1. The provider did not hand out an address (provisioning or a DHCP problem).
1. An account or billing restriction.
1. The modem needs a restart.

What to check:

* Compare with another device plugged straight into the modem.
* Check the provider's outage page or app.
* Check the registration and lock numbers in this report: if signal is fine, the cause is probably beyond your house.
* Restart the modem once.

### `partial_loss`

**Some channels are not locked.** Part of the downstream or upstream channels have lost lock.

Possible causes, most likely first (the order can change with the evidence):

1. Interference or loss at specific frequencies (noise, a failing amplifier or splitter at those frequencies).
1. A poor connector or damaged cable that hurts some frequencies more than others.
1. Channel maintenance or a change in the provider's channel plan (usually clears by itself).
1. A modem tuner or firmware problem (rare).

What to check:

* Open the Channels tab and look at the frequencies of the unlocked channels.
* Check whether the same channels lose lock again later.
* Inspect connectors and splitters; remove any splitter you do not need.

### `ds_power_high`

**Downstream power is too high.** Downstream power above the good range.

Possible causes, most likely first (the order can change with the evidence):

1. The signal arrives strong (close to an amplifier or tap) and needs an attenuator.
1. A provider amplifier or tap is set too high.
1. A splitter or amplifier in the house that adds gain.
1. A reading problem in the modem (rare).

What to check:

* Remove any signal booster or amplifier you own; test again.
* Ask the provider whether an attenuator (pad) at the demarcation point suits your line.
* Compare values at different times of day to see whether they drift.

### `ds_power_low`

**Downstream power is too low.** Downstream power below the good range.

Possible causes, most likely first (the order can change with the evidence):

1. Too much loss on the line: a long run, too many or poor splitters, aged cable.
1. A loose, corroded or poorly crimped connector.
1. Damaged or water-affected cable outdoors or in a wall.
1. A provider tap or amplifier problem outside the house.

What to check:

* Tighten every coax connector by hand, from the modem to the wall.
* Remove splitters you do not need; test with the modem on the first outlet after the provider's entry point.
* Look for kinks, cuts or water in the cable.
* If it stays low, the provider needs to check the line.

### `us_power_high`

**Upstream power is too high.** Upstream power above the good range: the modem is shouting to be heard.

Possible causes, most likely first (the order can change with the evidence):

1. Noise on the return path makes the modem raise its upstream power to compensate.
1. Loss on the line (splitters, loose or corroded connectors, damaged cable) that the modem has to compensate.
1. The modem sits far from the provider's node (long run).
1. A provider-side upstream problem.

What to check:

* Remove splitters and test with the modem on the first outlet.
* Tighten and inspect connectors; replace any that are corroded.
* If upstream power is near the top of the range and levels keep rising, ask the provider to check the return path.

### `us_power_low`

**Upstream power is too low.** Upstream power below the good range.

Possible causes, most likely first (the order can change with the evidence):

1. The modem is very close to the provider's equipment and the provider tuned it low.
1. An amplifier in the line adds upstream gain.
1. A reading problem in the modem (rare).

What to check:

* Compare with the downstream values: low upstream with normal downstream is often harmless.
* Ask the provider only if you also see lost packets or lock losses.

### `snr_all_low`

**Signal-to-noise is low on all downstream channels.** SNR below the good range on nearly every downstream channel.

Possible causes, most likely first (the order can change with the evidence):

1. The signal is too weak or too strong overall, so noise dominates.
1. Noise from inside the house: a poor connector, a bad splitter, a device leaking interference.
1. Noise on the provider's network shared with your neighbours.
1. A failing amplifier or tap.

What to check:

* Compare at a quiet time of day and in the evening: noise that follows neighbours' use points at the provider's network.
* Remove splitters and test at the first outlet.
* Tighten or replace connectors.
* Ask the provider whether neighbours report problems.

### `snr_subset_low`

**Signal-to-noise is low on some channels.** SNR below the good range on a subset of downstream channels.

Possible causes, most likely first (the order can change with the evidence):

1. Ingress from cellular (LTE) signals around 600 to 700 MHz leaking in through a poor connector or damaged shield.
1. Interference in a narrow band of frequencies (a device, a faulty amplifier or filter).
1. Loss rising with frequency (aged cable, a long run, a poor splitter): the highest channels suffer first.
1. An issue on the provider's network at those frequencies.

What to check:

* Check which frequencies are affected on the Channels tab.
* Replace suspect connectors and splitters; make sure no connector is loose.
* Look for a pattern with time of day, or with a nearby device switching on.
* Give the provider the frequencies and numbers below.

### `uncorrectable_clean`

**Packet loss while signal levels look fine.** Uncorrectable codewords although power and SNR are in range.

Possible causes, most likely first (the order can change with the evidence):

1. Impulse noise: short bursts of interference, for example from an appliance, a motor or a loose connector.
1. Ingress in a narrow band that the averaged SNR does not show.
1. A poor connector or splitter that fails only intermittently.
1. A problem on the provider's network.

What to check:

* Note when the errors happen and what else is on at that time (appliances, heating, lights).
* Check the Channels tab for the channels with most errors.
* Tighten or replace connectors.
* If it continues, ask the provider to check the line for noise.

### `uncorrectable_levels`

**Packet loss together with weak signal levels.** Uncorrectable codewords and some power or SNR values out of range.

Possible causes, most likely first (the order can change with the evidence):

1. The weak levels themselves cause the errors: fix those first.
1. Noise on top of the level problem.

What to check:

* Follow the level findings above first (power, SNR).
* Check whether the errors disappear when the levels are back in range.

### `uncorrectable_bursts`

**Bursts of uncorrectable errors.** Short periods with uncorrectable codewords, calm now.

Possible causes, most likely first (the order can change with the evidence):

1. Something in or near the house that runs at those times (an appliance, heating, lighting) or time-bound noise on the provider's network.
1. Impulse noise from a loose connector or a device.
1. A provider-side event.

What to check:

* Compare the time of each burst on the Events tab with what runs in the house.
* Check connectors.

### `lock_loss`

**The modem keeps losing lock.** Several lock or registration losses without a restart.

Possible causes, most likely first (the order can change with the evidence):

1. Something time-bound: a device switching on, heat on the line, or the provider's maintenance.
1. An intermittent fault: a loose connector, a failing splitter or a damaged cable moving.
1. Instability on the provider's network.
1. An unstable power supply for the modem.

What to check:

* Check the Events tab for the times and look for a pattern.
* Wiggle-test connectors gently while watching the lock count.
* Plug the modem straight into a wall outlet, not a power strip with other devices.
* Give the provider the times below.

### `modem_restarts`

**The modem restarted.** Uptime went back to zero.

Possible causes, most likely first (the order can change with the evidence):

1. A firmware update pushed by the provider.
1. Scheduled provider maintenance, which often runs at night.
1. A power blip, a loose power plug or an unstable outlet.
1. The modem crashed (overheating, a firmware bug); more likely when it repeats.
1. Someone restarted or reset it.

What to check:

* Check the exact times on the Events tab against power cuts or maintenance notices.
* Make sure the modem has air around it and a firm power connection.
* If it repeats, note the times and tell the provider.

### `power_jumps`

**Signal levels jump.** Power moved by 3 dB or more between two polls.

Possible causes, most likely first (the order can change with the evidence):

1. A connector or cable that makes and breaks contact.
1. Temperature changes affecting cable or amplifiers.
1. A provider amplifier or tap switching.
1. Someone moved or touched the cable.

What to check:

* Check the connectors and cable runs for movement.
* Compare the times on the Events tab with your own activity.

### `exporter_flaky`

**The exporter's reads fail from time to time.** Several failed polls in 24 hours, working now.

Possible causes, most likely first (the order can change with the evidence):

1. Something that happens at those times (a backup, a Wi-Fi roam, a nightly reboot).
1. The modem's web page is slow or busy, or someone else logs in to it.
1. Packet loss between the exporter and the modem.

What to check:

* Check the poll time chart on the History tab.
* Raise MODEM_TIMEOUT / POLL_INTERVAL if the modem answers slowly.
* Do not stay logged in to the modem's own web page: it allows one session.

## Bands used

| Measure | Good | Marginal-or-worse |
|---|---|---|
| Downstream power | -7 to +7 dBmV | outside (bad beyond -10 / +10) |
| Downstream SNR, SC-QAM | 33 dB or more | below (bad under 30) |
| Downstream MER, OFDM | 38 dB or more | below (bad under 34) |
| Upstream power, SC-QAM | 35 to 49 dBmV | outside (bad beyond 30 / 52) |
| Uncorrectable codeword ratio | under 1e-06 | marginal from 1e-06, bad from 0.0001 |

## Adding a rule

Add a `Rule(...)` to `RULES` with its detect function, one test per behaviour in
`tests/test_diagnosis.py`, and a section in this file (a test checks that every rule id is listed
here). Keep to the same bands, and keep the wording to "possible".
