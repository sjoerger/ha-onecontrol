# OneControl HACS Integration — Technical Specification

## 1. Purpose and Scope

`ha_onecontrol` is a Home Assistant BLE integration for Lippert/LCI OneControl gateways. It provides native entity discovery and control for relays, lights, HVAC zones, covers, tanks, generator telemetry, and diagnostics.

This document describes the current HA-native implementation and excludes mobile bridge specifics.

## 2. Integration Snapshot

- **Domain:** `ha_onecontrol`
- **Primary runtime component:** `OneControlCoordinator`
- **Platforms:** `binary_sensor`, `button`, `climate`, `light`, `sensor`, `switch`
- **Transport:** BLE GATT via Home Assistant Bluetooth stack
  - MyRvLink BLE data transport for original gateways
  - IDS-CAN-over-BLE transport for CAN-BLE gateways such as Unity XZ and experimental Unity X180T
- **Coordinator mode:** push/event-driven (`update_interval=None`)

## 3. Configuration and Entry Setup

- BLE discovery uses Lippert manufacturer advertisement data, known service UUIDs, and the `LCIRemote` local-name prefix.
- Config flow supports two pairing models:
  - push-to-pair gateways
  - PIN-based gateways
- Experimental X180T discovery uses the official app's X180T primary service UUID and modern Lippert TLV advertisement metadata when available.
- Core credentials:
  - `gateway_pin` (required)
  - `bluetooth_pin` (optional override)

## 4. Runtime Lifecycle

1. Entry setup creates coordinator and forwards platforms.
2. Initial connect runs as background task (non-blocking startup).
3. BLE session authenticates and enables notifications.
4. COBS/CRC decode pipeline parses protocol events.
5. Parsed state maps are updated and listener callbacks refresh entities.

## 5. Protocol and Transport Model

### 5.1 Authentication/session flow

The coordinator supports multiple mutually exclusive BLE/authentication families. This reflects the official app architecture, where older MyRvLink gateways, legacy PIN gateways, IDS-CAN BLE gateways, and X180T-style pairable CAN gateways share some GATT services but use different security gates.

For MyRvLink BLE gateways, the coordinator executes a two-step authentication sequence before normal event handling.

- **Auth service:** `00000010-0200-a58e-e411-afe28044e62c`
- **Seed characteristic:** `00000011-0200-a58e-e411-afe28044e62c`
- **Unlock status characteristic:** `00000012-0200-a58e-e411-afe28044e62c`
- **Key characteristic:** `00000013-0200-a58e-e411-afe28044e62c`
- **Auth status characteristic:** `00000014-0200-a58e-e411-afe28044e62c`

Session timing constants include `AUTH_TIMEOUT=10s`, `UNLOCK_VERIFY_DELAY=0.5s`, `NOTIFICATION_ENABLE_DELAY=0.2s`, and `BLE_MTU_SIZE=185`.

IDS-CAN BLE gateways use a different runtime path:

- **CAN service:** `00000000-0200-a58e-e411-afe28044e62c`
- **CAN write characteristic:** `00000001-0200-a58e-e411-afe28044e62c`
- **CAN read/notify characteristic:** `00000002-0200-a58e-e411-afe28044e62c`
- **CAN software part/version characteristic:** `00000004-0200-a58e-e411-afe28044e62c`
- **CAN password unlock characteristic:** `00000005-0200-a58e-e411-afe28044e62c`

CAN-BLE gateways may also expose the key/seed service used by the official app before opening CAN traffic:

- **Key/seed service:** `00000010-0200-a58e-e411-afe28044e62c`
- **Seed/unlock status characteristic:** `00000012-0200-a58e-e411-afe28044e62c`
- **Key characteristic:** `00000013-0200-a58e-e411-afe28044e62c`

The official X180T/CAN-BLE key/seed cipher is `0xC81D7F20`. Unity XZ-style CAN-BLE gateways have been observed working without BLE SMP bonding, relying instead on GATT-level CAN-BLE authentication and IDS-CAN session behavior. X180T appears to be a hybrid: CAN-BLE runtime plus official-app BLE bonding and key/seed unlock.

### 5.2 Frame handling

- COBS framing with CRC checks
- typed event parsing for relay/light/HVAC/tank/system events
- unknown or invalid frame discard with counters

Data transport uses:

- **Data service:** `00000030-0200-a58e-e411-afe28044e62c`
- **Write characteristic:** `00000033-0200-a58e-e411-afe28044e62c`
- **Read/notify characteristic:** `00000034-0200-a58e-e411-afe28044e62c`

MyRvLink event byte identifiers include (non-exhaustive):

- `0x01` gateway info, `0x02` command response, `0x05/0x06` relay, `0x08` dimmable, `0x09` RGB,
- `0x0B` HVAC, `0x0C/0x1B` tank, `0x0D/0x0E` h-bridge, `0x0F` hour meter, `0x20` RTC.

IDS-CAN BLE transport uses CAN wire frames over `CAN_WRITE`/`CAN_READ`, not MyRvLink COBS data frames. V2 BLE CAN notifications are packed with a leading notification type byte:

- `0x01` Packed device advertisement, expanded into synthetic NETWORK, DEVICE_ID, DEVICE_STATUS, and FakeCircuitID IDS-CAN frames
- `0x02` ElevenBit, one reconstructed 11-bit IDS-CAN frame
- `0x03` TwentyNineBit, one reconstructed 29-bit IDS-CAN frame

The coordinator claims a LocalHost IDS-CAN source address, emits NETWORK identity frames, opens REMOTE_CONTROL sessions when needed, and queues CAN commands while the short-lived CAN-BLE connection is between reconnect windows.

### 5.2.1 Lippert manufacturer advertisement parsing

Older gateways can be interpreted using the first byte of Lippert manufacturer data as a legacy `PairingInfo` byte:

- bit 0: push-to-pair button present on bus
- bit 1: pairing currently enabled / Connect button active

Modern IDS-CAN / X180T advertisements use the official app's TLV format instead. Home Assistant/Bleak exposes manufacturer data after the company identifier, so records are parsed as:

`[length][type][payload...]`

`length` includes the type byte, not the length byte.

Known TLV types:

| Type | Name | Payload |
|------|------|---------|
| `0` | `ConnectionInfo` | 2 bytes: status/capability, pairing flags |
| `1` | `BleCanGatewayProtocolVersion` | 1 byte; values `>= 68` map to official gateway version `V2_D` |
| `5` | `PairingInfo` | 1 byte; bit 0 indicates push-to-pair button present |

`ConnectionInfo` status lower nibble maps to official BLE capability:

| Value | Official capability | Integration pairing method |
|-------|---------------------|----------------------------|
| `0` | `DisplayOnly` | PIN/passkey |
| `1` | `DisplayYesNo` | none |
| `2` | `KeyboardOnly` | none |
| `3` | `NoIO` | push-button / Just Works |
| `4` | `KeyboardAndDisplay` | none |

The pairing byte uses bit 0 for pairing supported and bit 1 for pairing available now. Button presence alone is not treated as the full pairing method; official behavior derives pairing method from `ConnectionInfo.BleCapability`.

### 5.2.2 Unity X180T gateway model

Experimental X180T support is based on official app handling rather than local hardware validation.

- **X180T primary discovery service:** `0000000f-0200-a58e-e411-afe28044e62c`
- Official scan result type implements pairable gateway, CAN gateway, manufacturer-data, and key/seed interfaces.
- Runtime connection is `RvGatewayCanConnectionBle`, not MyRvLink.
- Official app stores an empty CAN password for X180T (`string.Empty`) while still using BLE pairing metadata and key/seed exchange.
- X180T uses CAN-BLE runtime service `00000000-0200-a58e-e411-afe28044e62c` after pairing/bonding.
- X180T key/seed cipher is `0xC81D7F20`.

The first experimental release classified X180T and routed it to CAN-BLE, but field logs showed that pre-connect BlueZ Just Works pairing could still fail before service discovery. The follow-up changed X180T push-button handling to more closely match official app ordering: register a Just Works agent, connect GATT first, then call `pair()` post-connect. If bonding or `CAN_READ` subscription fails, the coordinator now fails the attempt instead of marking the gateway authenticated and attempting CAN writes without service discovery.

### 5.3 Identity model

- Canonical device join key: `(table_id, device_id)` encoded as `tt:dd`
- all per-device runtime maps and metadata binding use this key

### 5.4 BLE adapter source pinning

The OneControl gateway requires BLE pairing (LTK/bond) to authenticate the UNLOCK_STATUS characteristic read (GATT ATT layer requires encryption). BlueZ stores LTK bonds **per physical adapter** under `/var/lib/bluetooth/<adapter_mac>/<device_mac>/`. ESPHome BT proxies maintain their own independent bond storage in device NVS flash — inaccessible to BlueZ. Consequently, routing a connection through a proxy that has never bonded to the gateway fails immediately with ATT error status=5 (Insufficient Authentication).

This constraint applies to gateway families that require BLE SMP pairing/bonding. It does not necessarily apply to all CAN-BLE gateways. Unity XZ-style CAN-BLE operation has been observed working through an ESPHome BT proxy, which suggests that this gateway family can operate through ordinary proxied GATT reads/writes/notifications once the application-layer CAN-BLE unlock/session behavior succeeds. In practical terms: gateways requiring BLE SMP pairing need local BlueZ access; CAN-BLE gateways that only require GATT-level authentication may work through ESPHome proxies.

HA's default adapter selection (`async_ble_device_from_address`) picks the "best" source from the scanner pool at connect time, which may resolve to whichever adapter has the strongest RSSI — often a nearby proxy at startup.

**Fix (v1.0.16):** The coordinator learns and persists the adapter source that produced the first successful Step-1 auth.

- On connect, `bluetooth.async_scanner_devices_by_address(hass, address, connectable=True)` is called to enumerate all current scanner candidates.
- If `entry.options[CONF_BONDED_SOURCE]` is set, the coordinator filters candidates to that source and passes the matching `BLEDevice` to `establish_connection`.
- After successful Step-1 auth (`UNLOCK_STATUS` read returns unlocked), `hass.config_entries.async_update_entry` persists `CONF_BONDED_SOURCE = scanner.source` (the hciX MAC or proxy name) to config entry options.
- If the pinned source is not currently in the scanner pool (adapter offline/out of range), the coordinator falls back to `async_ble_device_from_address` and re-learns the new source on the next successful auth.

The `BluetoothScannerDevice` attributes used are `.ble_device` (`BLEDevice`) and `.scanner.source` (str — hciX MAC address for local adapters, proxy hostname for ESPHome proxies).

**Fix (v1.0.19) — Boot connection via local HCI preferred:** The v1.0.16 fix stored the scanner source that produced the first successful auth. On HAOS, the local hci0 adapter is reported by HA's scanner pool with the same MAC that BlueZ advertises (for example, `<adapter_mac>`), not a hostname. However, at cold boot `CONF_BONDED_SOURCE` may still hold a proxy source from a prior session, causing an immediate ATT INSUF_AUTH (error 19) before the fallback re-learns.

The v1.0.19 fix adds:
- `async_get_local_adapter_macs()`: queries the BlueZ D-Bus `org.bluez.Adapter1` objects to enumerate all local HCI adapter MAC addresses.
- `async_is_locally_bonded(address)`: checks `org.bluez.Device1.Paired` to confirm a BlueZ bond exists for the gateway.

On connect, if a local HCI adapter is available in the scanner pool *and* BlueZ confirms a bond, that adapter is strongly preferred over any ESPHome proxy for that candidate set, regardless of RSSI. A single first-attempt error 19 at cold boot (BlueZ SMP not yet ready) is accepted as unavoidable gateway timing behavior.

### 5.5 RGB light protocol

RGB light status is delivered in `0x09` frames with the following layout (confirmed from Android `DeviceStatusParser.kt` / `RgbLightStatus`):

```
[EventType (1)][DeviceTableId (1)][DeviceId (1)][StatusBytes (8)]...
```

Each device occupies 9 bytes: `DeviceId (1) + StatusBytes (8)`. The 8 `StatusBytes` map as:

| Offset | Field        | Notes |
|--------|--------------|-------|
| 0      | Mode         | 0=Off, 1=Solid, 2=Blink, 4=Jump3, 5=Jump7, 6=Fade3, 7=Fade7, 8=Rainbow, 127=Restore |
| 1      | Red          | 0–255 |
| 2      | Green        | 0–255 |
| 3      | Blue         | 0–255 |
| 4      | AutoOff      | minutes (0xFF = disabled) |
| 5      | IntervalHi   | effect interval, big-endian high byte |
| 6      | IntervalLo   | effect interval, big-endian low byte |
| 7      | Reserved     | |

`isOn = mode > 0`. There is no brightness byte; HA-facing brightness is derived as `max(R, G, B)`.

ActionRgb (command `0x44`) SOLID wire format:
```
[CmdId_lo][CmdId_hi][0x44][TableId][DeviceId][mode][R][G][B][autoOff]
```
`autoOff=0xFF` (disabled) is the correct default; `autoOff=0` means auto-off after 0 minutes and causes the device to extinguish the light immediately after the command is received.

Brightness control in HA is implemented by scaling R/G/B channel values proportionally: `ch_scaled = min(255, round(ch * brightness / max(R, G, B)))`.

### 5.6 H-Bridge Cover Control (Awning/Slide)

An "awning" is not a distinct device type at the protocol level — it's a generic `RelayHBridge` motor driver (`DEVICE_TYPE==33`), the same class slides/roof-lifts use. No official documentation exists for this device family; everything below was reverse-engineered from the decompiled vendor Android/MAUI app cross-checked against real BLE captures.

**Status frame** (event `0x0D`/`0x0E`, `parse_cover_status`): status byte `0xC0`=stopped, `0xC2`=opening, `0xC3`=closing. Position is **always `0xFF`/unavailable** on every hardware unit tested — no live position feedback exists for this integration to build on. Current draw is at frame bytes 5-6 (`uint16` BE `/256` = Amps; `0xFFFF` = device doesn't report it, seen on Slides where only the Awning wires up this field), mirroring the IDS-CAN `RELAY_TYPE_2_STATUS_PARAMS` layout. Confirmed exhaustively (2026-10-01, 558 real `CoverStatus` frames across all four Slides on one coach, ~139-141 per slide): **zero** reported current — every single frame has `0xFFFF`. This held across both slide drive mechanisms present on that coach (Schwintek rack-and-pinion and hydraulic ram) — see the drive-type note below.

**Command frame** (`ActionHBridge`, cmd `0x41`, `build_action_hbridge`): 6 bytes, `[cmdid_lsb][cmdid_msb][0x41][table][device][command]`. The command byte uses `RelayHBridgeDirection` numbering, **not** the vendor's `HBridgeCommand` enum (the two decompiled enums overlap on small integers for different things): `Stop=0x00`, `Forward=0x02` (extend), `Reverse=0x03` (retract) — all three confirmed against real hardware across many trials. The overall frame shape is pattern-matched from other single-device action builders and has not been confirmed against real official-app BLE traffic (there's no MyRvLink-layer source for it in the decompiled code, only the transport-agnostic bare-command-byte layer).

**Hold-to-move mechanism**, confirmed from decompiled `LogicalDeviceRelayHBridgeMomentary.cs`: the vendor app resends the direction command every 500ms while a button is held, and the device has its **own 800ms auto-stop watchdog** if no fresh direction command arrives — a real, vendor-confirmed safety backstop independent of anything this integration does. Neither the wall switch nor the vendor app has a dedicated Stop button — the only stop mechanism on either is releasing the button. The vendor never trusts a single Stop send either (`MaxStopCommands=5` on release; a dedicated panic-stop path retries 10x at 500ms intervals) — this integration follows the same pattern (`_send_hbridge_stop_burst`).

**Current signatures differ sharply by direction:**

| | Retract (closing) | Extend (opening) |
|---|---|---|
| Steady running | 0.6-8.4A | ~1.7-2.2A (tight band) |
| End-of-travel signature | 15-17A held 2+ samples at the fully-retracted mechanical stop | ~10.2-10.3A impact ramp at full extension (up to 13A if restarting from an already-extended position) |
| If driven past the limit | N/A (hard mechanical stop) | Current does **not** return to baseline — plateaus 6-10A for as long as it's driven |

Extend has **no device-side backstop past full extension** — there is no auto-reverse (an earlier working assumption to the contrary was directly contradicted by the user holding the wall switch continuously for 10s past the limit with no self-correction). Driven further, the fabric simply keeps wrapping backward on the roller toward the RV sidewall; only a human, the current-based auto-stop detector, or the runtime watchdog can end it.

**Auto-stop detection** (`protocol/cover_inference.py`, `coordinator.py`): `CoverStallInference` is a generic streak-based detector parameterized by `target_state` ("closing" for retract, "opening" for extend), one instance per direction:

- **Retract**: 10.0A threshold, 2-sample confirm (the real signal is noisy enough to need it). Also feeds the passive `is_closed` inference via `get()`/`update()` — `True` only after a closing motion ends in a confirmed stall, `False` the instant any opening motion is observed, `None` until either has been seen.
- **Extend**: 4.0A threshold, 1-sample confirm (the ramp is fast and clean — a 2-sample confirm was tried first and let the awning overshoot further, since by the 2nd confirming sample current was already near the unimpeded peak), plus a 2-sample warm-up gate (skips the startup inrush spike, which alone regularly exceeds this low a threshold).

Both `_hbridge_close_loop` and `_hbridge_open_loop` resend their direction command every 500ms and check `is_stalled()` each iteration — but rather than a plain sleep between resends, both wait on a shared `asyncio.Event` per device (`coordinator._hbridge_stall_events`) that `_update_cover_stall_inference` sets the instant a detector fires, so the loop reacts within milliseconds instead of waiting up to a full 500ms for its own poll cycle. Runtime watchdogs (60s close, 40s open) are a backstop against a missed/failed detection, not the primary stop mechanism.

A current-*dip* based trigger for extend (`ExtendDipDetector`, same module) was also built and live-tested: four independent trials showed a ~1s current dip-then-recover pattern immediately preceding the ramp, matching a user-observed physical pause at full extension almost to the second, and triggering on it recovered nearly a full second versus the ramp-based trigger. It was **reverted** after a 5th live trial produced a false-early-stop (the awning stopped ~2s short of full extension) — the margin between confirmed real dips and confirmed false triggers proved too thin (~0.3A) on the trial count available. The class remains in the module, unwired, in case it's worth revisiting with substantially more data.

**Known limitations:**
- `is_closed` is a best-effort current-based inference, not a measured value — no minimum-duration guard is enforced, so a mid-travel obstruction producing the same current spike as a real stop would also read as "closed."
- Extend auto-stop carries a small, user-accepted current-threshold overshoot (roughly the ~300ms BLE status-frame reporting gap plus physical motor/roller stop momentum) — validated across multiple trials as minor and not causing problems on subsequent retracts.
- Since position is never available, `OneControlCover` sets `assumed_state = True`. Without it, the stock HA cover card infers "fully open"/"fully closed" purely from `is_closed` and greys out the opposite directional button after any partial motion — there is no way to represent "partially extended" otherwise.

**Slide drive mechanism is protocol-invisible (2026-10-01):** One coach with both Schwintek (rack-and-pinion) and hydraulic slides confirms the protocol doesn't distinguish them at all. Compared the actively-moving device across four real close cycles — three Schwintek slides (bedroom, microwave, stove) and one hydraulic slide (living room): identical frame shape in every case (status cycles cleanly `0xC0`↔`0xC3`, position always `0xFF`, current always `0xFFFF`, status updates roughly every 4s while moving). Close durations (21-25s) varied by slide size, not by drive type — the two closest-duration runs were one Schwintek and the hydraulic unit. `DEVICE_TYPE==33` (`RelayHBridge`) really is one generic device family regardless of what motor/mechanism sits behind it; nothing in the OneControl protocol surfaces which mechanism a given device uses, so this integration has no way to special-case behavior per drive type even if a future need arose to.

**Duplicate-frame debounce (2026-09-29):** Debug capture showed the gateway link occasionally delivering the *same* `CoverStatus` frame twice, a few ms apart — every event type in the log, not just covers, so this is a link-level artifact (suspected stale BLE client/scanner not fully torn down on a prior reconnect), not something specific to this device family. Harmless everywhere else in the coordinator (dict-keyed "latest state" consumers just overwrite with the same value twice), but `CoverStallInference` counts discrete samples: a duplicated frame silently doubles the effective sample rate. This let the extend detector's 2-sample warm-up gate elapse after only **one** real motor sample, so it evaluated current on what was actually still the 2nd sample overall — the startup inrush spike the warm-up exists to skip — and fired `extend_impact_confirmed` on it almost immediately (~730ms into a run, well short of the real ~10.2A impact signature). `_update_cover_stall_inference` (coordinator.py) now drops a `CoverStatus` event that exactly matches the immediately-prior `(status, position, current_draw)` for that device key within `_COVER_STATUS_DEDUP_WINDOW_S` (50ms) — comfortably below the ~200-500ms real sample spacing, comfortably above the single-digit-ms duplicate gap — before either stall detector sees it. Verified against the actual failing trace: replaying the recorded samples through the fixed logic keeps the sample count at the real value (2, not 4) at the point the warm-up used to expire early. Root link-level cause not fixed (or fully confirmed) at the protocol layer; this debounce is a defensive guard against it recurring, independent of whether it does.

### 5.7 Leveler Status (Type 4)

Event `0x10` covers only **Leveler Type 4** — three other leveler hardware families exist in the decompiled source (`Leveler1DeviceStatus`=18, `Leveler3DeviceStatus`=19, `Leveler5DeviceStatus`=20, i.e. events `0x12`/`0x13`/`0x14`) with entirely different event codes this integration does not parse. Confirm a given coach reports `0x10` before assuming this layout applies (real capture showed 1,532 occurrences of `0x10` and zero of the other three on the one coach checked so far).

**Frame shape mirrors the H-bridge cover frame** (§5.6): `[eventType][tableId]` followed by one or more repeating 9-byte device blocks, `[deviceId][8-byte LogicalDeviceLevelerStatusType4 payload]`. Every real capture on file so far carries exactly one block (11-byte total frame length), but `parse_leveler_status` loops over N correctly.

Per-device 8-byte payload:

| Byte(s) | Field | Notes |
|---|---|---|
| 0 | Flags bitmask | `0x01` is_level, `0x02` jacks_fully_retracted, `0x04` jacks_grounded, `0x08` jacks_moving, `0x10` excess_angle, `0x20` excess_twist |
| 1 | `screen_selected` | `LogicalDeviceLevelerScreenType4` enum — which console UI screen is active (`Home=0`, `AutoLevel=1`, `JackMovementManual=2` confirmed; ~14 more named values not individually decompiled), **not** a jack position |
| 2-4 | `ButtonsEnabledRaw` | 24-bit, console-UI-only — not exposed as an entity |
| 5-7 | X/Y bubble-level angle | bit-packed, see below |

X/Y angle decode (read directly from the vendor property getters, not inferred):

```
x_angle = (upper nibble of byte 5) + (upper 5 bits of byte 6) / 32.0, negated if bit 2 of byte 6 is set
y_angle = (lower nibble of byte 5) + (upper 5 bits of byte 7) / 32.0, negated if bit 2 of byte 7 is set
```

**Validated against real hardware**, not just the decompiled source: a real idle capture (`table=0x16 device=0x0B`, raw `10160b0000fffea7001107`) decoded to `x_angle=+0.0625°` / `y_angle≈0.0°` with all flags false. Cross-checked three independent ways: (1) jacks were confirmed physically deployed, matching `jacks_fully_retracted=False`; (2) the coach was confirmed near-level by feel, matching near-zero angles on both axes; (3) the console's own leveling screen displayed front/back `0.0` and left/right `+0.1`, an exact match to the computed values at the console's one-decimal display precision, and also identifies **X = left/right, Y = front/back**.

This replaced a prior implementation that was never checked against the vendor app and had every field wrong: it treated byte 0 bit 0 as "leveler operating" when it's actually `is_level` (true when level is *achieved* — the opposite sense), byte 0 bit 1 as "level achieved" when it's actually `jacks_fully_retracted` (an unrelated concept), and byte 1 as a 4-value jack-position code when it's actually a 17-value console-screen enum. This fully explained a user-reported "backwards" symptom: the old "is_active" attribute read true exactly when the jacks had *finished* moving and settled, not while they were working.

**Validated against a real AutoLevel cycle (2026-10-01):** a full capture from a genuinely non-level start (`x=-0.594°`, `y=+1.344°`) through AutoLevel completion (`temp/` debug log, device `table=0x16 device=0x0b`, 29 distinct flag/screen transitions over ~2.5 minutes) confirms:

- `jacks_moving` behaves exactly as expected as an activity signal — it toggles `True` for each discrete jack-adjustment pulse and `False` during each pause-and-measure interval between pulses, matching the "move a little, check, move a little more" pattern of a real AutoLevel run.
- `jacks_grounded` and `is_level` are **not coupled together** the way the vendor's own `Leveler4RunnerSim` demo/simulator code suggested (see `temp/LEVELER_PROTOCOL_FINDINGS.md` Key finding #4 for the original, simulator-only hypothesis — now superseded). On real hardware, `jacks_grounded` went `True` (flags `0x04`) a full ~10 seconds *before* `is_level` followed (flags `0x05`), with `jacks_moving` cycling in between. So `jacks_grounded` is an earlier, independent "jacks have made solid ground contact" signal, much closer to its literal name than to "leveling operation finished."
- `is_level`'s tolerance is **not symmetric** between axes: it went `True` at `x=-0.031°` / `y=-0.438°` — Y (front-back) was still well off zero by the console's own one-decimal display precision while X (left-right) was essentially zero, yet `is_level` fired anyway. Treat `is_level` as the firmware's own composite judgment call, not a simple "both axes within N degrees" check you could re-derive from `x_angle`/`y_angle` alone.
- **Sign convention confirmed**: negative `y_angle` = nose-low (front of coach down). User cross-checked directly against the physical result: AutoLevel in this run (and "most runs," per the user) calls `is_level=True` while the coach is still noticeably nose-low, and they routinely finish by manually raising the front afterward via the `JackMovementManual` screen until the console reads closer to `0.0`. That manual-raise sequence shows up directly in the capture: `y_angle` climbs from `-0.438°` → `-0.125°` → `+0.062°` → `+0.156°` exactly as `screen_selected` switches from `AutoLevel` to `JackMovementManual`. **Practical implication**: `is_level`'s front-back tolerance is looser than what a user actually wants — don't treat `is_level=True` as "actually level" for anything front-back-sensitive. `y_angle` is the trustworthy signal for that; `is_level` is not a substitute for watching it directly. Also observed: `is_level`/`jacks_grounded` both drop back to `False` the instant manual jack movement is engaged (`screen_selected` → `JackMovementManual`), even when the angle at that moment is arguably about as close to level as the reading that *was* called level — suggesting these flags clear on manual-movement-engaged, not purely on crossing an angle threshold.
- `jacks_fully_retracted` was **not** observed going `True` in this capture — the capture ended with jacks still down (screen back to `Home`, all flags false) before a retract was captured. Still open.
- `excess_angle`/`excess_twist` never fired (coach never got far enough out of tolerance to test them) — still open, and only testable from a deliberately extreme starting tilt.

## 6. State and Entity Model

- Switch entities map relay actions and status.
- Light entities include dimmable and RGB variants.
- Climate entities model per-zone HVAC mode/fan/setpoint state.
- Sensor/binary/button entities expose tanks, system status, lockout, diagnostics, and controls.
- Cover entities (Awning/Slide) expose full Open/Close/Stop control (`assumed_state = True` — see §5.6),
  backed by the current-based auto-stop loops. `sensor.<device>_motor_current` and a text-state sensor
  (`sensor.<device>_cover_state`, predates the cover entity) also exist per device.
- Leveler (Type 4) sensor entities per device: a status sensor summarizing the confirmed flag bits (with
  all flags/screen/angles as attributes), plus separate front-back and left-right tilt angle sensors in
  degrees — see §5.7.

## 7. Command and Control Surface

- Relay and light action commands route through coordinator write path.
- HVAC command path includes pending-window suppression and setpoint retry logic.
- Metadata refresh and lockout/maintenance actions are exposed via platform controls.
- H-bridge cover control resends its direction command every 500ms while active (matching the vendor
  app's own hold-to-move cadence) and stops on a current-based auto-stop detector, a runtime watchdog, or
  explicit cancellation — see §5.6 for the full detector/loop design.

Command builder wire format is:

`[cmd_id_lsb][cmd_id_msb][command_type][payload...]`

Key command types:

- `0x01` GetDevices
- `0x02` GetDevicesMetadata
- `0x40` switch action
- `0x41` h-bridge action
- `0x42` generator action
- `0x43` dimmable action
- `0x44` RGB action
- `0x45` HVAC action

Metadata response handling is explicitly correlated by cmd-id with response type semantics:

- `0x01` success-multi (staging)
- `0x81` success-complete (commit)
- `0x82` failure (including `0x0F` rejection path with retry scheduling)

Staged metadata commit requires count/CRC consistency and guards against cross-command contamination via pending cmd-id maps.

## 8. Reliability and Recovery

- background startup connection pattern
- reconnect backoff with cap
- heartbeat/liveness maintenance
- stale-stream timeout reconnection
- command-correlation counters for drift detection

Core operational timers:

- `HEARTBEAT_INTERVAL=5s`
- `RECONNECT_BACKOFF_BASE=5s`, `RECONNECT_BACKOFF_CAP=120s`
- `STALE_CONNECTION_TIMEOUT=300s`
- HVAC guard/retry constants: `8s` (mode/fan), `20s` (setpoint), `70s` (preset), setpoint retry delay `5s`, max retries `3`
- Switch optimistic guard: `1s`

## 9. Diagnostics and Observability

- integration diagnostics export coordinator state and protocol counters, including per-cover
  `current_draw` for troubleshooting the H-bridge auto-stop detectors (§5.6)
- metadata correlation and unknown-command statistics retained for troubleshooting
- entity availability reflects connection and data freshness

## 10. Security and Safety Notes

- H-bridge cover control (Awning/Slide) actively drives 19-39A motors with no limit switches and no
  device-side backstop for extend (§5.6) — both directions are gated on a current-based auto-stop
  detector plus a runtime watchdog, not a hardware safety mechanism. Detector thresholds are derived from
  a limited number of real hardware trials per direction and should be re-validated if this hardware
  family's behavior is ever seen to differ (different current draw, different travel timing, etc.).
- sensitive key-schedule values are not stored as plain constants
- PIN-based gateway behavior depends on host BLE capabilities
- gateway authentication is not a single mechanism across all models; BLE SMP bond, MyRvLink TEA unlock, CAN-BLE key/seed, and CAN password unlock may appear independently depending on controller family

## 11. Evolution Notes (Commit History)

Recent trajectory includes:

- **v1.0.16 — BLE adapter source pinning:** Eliminated post-reboot connection failures caused by HA routing the gateway connection through an ESPHome proxy that lacks the BlueZ bond. The coordinator now auto-learns and persists the bonded adapter source (`CONF_BONDED_SOURCE`) on first successful auth and pins all subsequent connections to it. See §5.4 for full design rationale.
- metadata orchestration hardening (gating, staged commit, retry behavior)
- startup/connect resiliency improvements
- HVAC command parity improvements
- relay bounce suppression
- migration to `ha_onecontrol` domain naming
- **v1.0.19 — Local HCI adapter preference at boot:** Added `async_get_local_adapter_macs()` (BlueZ D-Bus `org.bluez.Adapter1` enumeration) and `async_is_locally_bonded()` (BlueZ `Device1.Paired` check). At connect time the coordinator now strongly prefers a bonded local HCI adapter over any ESPHome proxy, eliminating the ATT INSUF_AUTH error that occurred at cold boot when `CONF_BONDED_SOURCE` held a stale proxy source. See §5.4 for design detail.
- **v1.0.20 — RGB light fixes (issue #1):** Three bugs corrected: (1) `auto_off` command field defaulted to `0` (immediate auto-off) instead of `0xFF` (disabled) — lights turned on but the device extinguished them immediately; (2) the `0x09` status frame `AutoOff` byte (offset 4 of StatusBytes) was misread as brightness, causing HA to always report 0% brightness; (3) the `ATTR_BRIGHTNESS` kwarg was ignored on turn-on. Brightness is now derived as `max(R,G,B)` from the status frame and encoded by proportional R/G/B channel scaling on commands. See §5.5 for RGB protocol detail.
- **v1.0.30 — IDS-CAN BLE / Unity XZ support:** Added CAN-BLE transport support using `CAN_WRITE`/`CAN_READ`, CAN software part/version decoding, CAN password unlock, key/seed unlock where present, LocalHost source claiming, V1/V2 CAN notification decoding, and REMOTE_CONTROL session handling. Unity XZ-style CAN-BLE has been observed working through ESPHome BT proxy because it appears to rely on GATT-level authentication rather than mandatory BLE SMP bonding.
- **v1.0.31 — Experimental X180T support:** Added the official X180T primary service UUID, modern Lippert TLV manufacturer data parsing, official `ConnectionInfo` pairing-method mapping, X180T gateway-family config data, empty X180T CAN password handling, and X180T routing into CAN-BLE with key/seed cipher `0xC81D7F20`.
- **v1.0.32 — X180T connect-first pairing follow-up:** Updated X180T push-button pairing order to register the Just Works agent, connect GATT first, then call `pair()` post-connect, matching the official app flow more closely. Also added stale-bond cleanup for X180T and prevented CAN-BLE auth from marking the gateway authenticated when service discovery or `CAN_READ` subscription has not completed.
- **v1.0.43 — CAN-BLE NETWORK-frame aggregation:** IDS-CAN NETWORK (`mt=0x00`) frames are broadcast per node, each carrying that node's own protocol version and in-motion-lockout bits. The dispatcher previously overwrote gateway-level state from whichever frame arrived last, so the Protocol Version sensor flapped between every node's value several times a second and churned the recorder. Now tracked per source address and aggregated — in-motion lockout as the MAX across active nodes (parity with the official app's `LogicalDeviceService.InMotionLockoutLevel`), protocol version as the MAX observed on the bus — with a coordinator update pushed only when an aggregate actually changes.
- **v1.0.44 — H-bridge Awning cover control (Open/Close/Stop):** The `cover` platform was never registered in `PLATFORMS` — cover entities existed in code but never loaded. Fixed, then built out full control: `close_cover` (auto-retract, 10A/2-sample stall detector — validated over 10+ trials) already existed; `open_cover` (auto-extend) is new, gated on a 4.0A/1-sample/2-sample-warmup current-impact detector reached after several rounds of live-hardware tuning (see §5.6). Both loops share an event-driven wake-up so they react within ms of a detector firing instead of polling on a fixed interval — this measurably improved retract responsiveness too (500ms → 7ms observed reaction time on one trial). Added a `Motor Current` sensor per H-bridge device, `current_draw` to diagnostics export, and `assumed_state = True` on the cover entity (position is never available on this hardware, so the stock HA cover card was greying out the opposite directional button after any partial motion). A current-dip-based extend trigger was explored and reverted after a live false-early-stop — see §5.6.
- **v1.0.45 — Leveler Type 4 status sensors + cover-status duplicate-frame debounce:** Corrected the Type 4 leveler byte layout end to end — the previous parser had every field wrong (see §5.7) — added `x_angle`/`y_angle` tilt sensors validated against a real console readout, an entity-registry migration for the resulting sensor rename, and a config-flow `VERSION` drift fix (declared version had fallen behind the actual migration chain, risking a failed entry load on restart). Separately, root-caused the awning auto-extend stopping almost immediately: the gateway link was intermittently delivering duplicate `CoverStatus` frames, which doubled the extend detector's effective sample rate and made it fire on the startup inrush spike instead of skipping it (see §5.6's duplicate-frame debounce note). Live-verified on real hardware: the crack script ran its full intended duration post-fix instead of stopping in under a second.

## 12. Known Constraints

- PIN-based gateway paths may be constrained by adapter/proxy stack behavior
- X180T support remains experimental pending hardware validation; it combines BLE pairing/bonding, CAN-BLE runtime, and key/seed unlock in a hybrid model
- gateway firmware/protocol variance can require parser updates
- friendly naming depends on successful metadata completion
- H-bridge cover position is never available on hardware tested so far — `is_closed` and the auto-stop
  detectors are current-draw inference, not measured state/position; thresholds are derived from a
  limited number of hardware trials per direction (§5.6, §10)

## 13. Extension Guidelines

1. Keep `(table_id, device_id)` as the single device identity primitive.
2. Track command ids explicitly for multi-command concurrency safety.
3. Stage multi-part payloads and commit only on validated terminal frames.
4. Add observability counters before introducing new protocol surfaces.
5. Use guarded optimistic windows where delayed echoes are common.
