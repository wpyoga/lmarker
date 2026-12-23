# Lmark LK-300B protocol (from app v1.5.3, `com.limake.limake`)

Source: static analysis of the APK (androguard decompiler). No printer
traffic was captured. Items marked **UNVERIFIED** need a test on hardware.

## Link

- The printer uses **BLE GATT**, not classic Bluetooth serial.
  The app has dead classic-RFCOMM code (`createRfcommSocket`). The app does not use it.
- Service `0000FFE0-...`, write characteristic `0000FFE1-...`.
- App write type is *write without response* (`setWriteType(1)`).
- App requests MTU 203 and splits data into 200-byte chunks.
- The app sleeps 200 ms between chunks. It does not wait for write confirmation.
- Notifications: the app looks for `FFE9` under service `FFE1`. That service does not exist,
  so this code path probably never enables notifications.
  The reply flow works by accident through `onCharacteristicWrite` -> `readCharacteristic`. **UNVERIFIED**

## Version differences: 1.5.3 -> 1.5.5

The job format did not change. `createBTCode`, the byte tables, `ByteUtils`,
and the BLE service class are the same in both versions. Changes that matter:

- `OrderUtils.initWriteService`: if service FFE0 is missing, the app uses the first service.
  If FFE1 is missing, it uses the first characteristic. This suggests newer
  hardware may use other UUIDs. `lmarker` has the same fallback.
- `onBTActiveData`: on type 320 (LK-300B) **any** notification starts the job, even an empty one.
  On type 280 the reply must have at least one byte.
- Print button: on type 320, a label with superscript/subscript marks is rejected
  ("Content contains unsupported characters!"). The LK-300B does not need them.
- Print settings: when a label has a serial number, the orientation setting is forced to horizontal.
- The rest is UI (resource ids, layouts) and debug logging.

## Why jobs can get stuck (hypothesis)

1. The app always cuts 200-byte chunks, even if the MTU change failed. With MTU 23 a
   200-byte write is cut or dropped. The job header holds the total length,
   so the printer waits for bytes that never come.
2. No confirmation per chunk, only a fixed delay. A busy phone can lose chunks.
3. No timeout, no reset, no retry in the app.

`lmarker` uses the real MTU and confirmed writes to remove these causes.

## Command: status request

`01 23` (`0x01`, `'#'`). The app sends it first and starts the job after
**any** reply. The format of the reply is **UNKNOWN**. Run `lmarker inspect` and
record it.

## Command: print job

All multi-byte numbers are big-endian.

Header (13 bytes):

| Offset | Size | Meaning |
|---|---|---|
| 0 | 1 | `0x02` |
| 1 | 1 | `'A'` (0x41) |
| 2 | 2 | total job length, including `'E'` |
| 4 | 1 | job copies |
| 5 | 1 | cut: `'C'` half cut, `'L'` split line, `'N'` none |
| 6 | 1 | density 1..15. The app adds 7 when the value is 10 or more |
| 7 | 1 | letter spacing 0..20 |
| 8 | 1 | alignment: 1 left, 0 center |
| 9 | 2 | horizontal offset. Default 400 (type 280) or 384 (type 320 = LK-300B) |
| 11 | 1 | `int(length_adjust + 20)`, length adjust in percent |
| 12 | 1 | `int(up_down * 10 + 30)` |

Then one record per label, then the byte `'E'`.

Label record, in order:

| Size | Meaning |
|---|---|
| 1 | superscript/subscript count (0) |
| 1,1,1,1,1 | has serial; serial `num`; `num3` (zero-padded); `A`; `a` |
| 1 | label has a second line |
| 3 | sup+sub count, sup count, sub count (0) |
| 1 | 1 when length is automatic |
| 1 | 0 |
| 1 | number of Chinese characters |
| 1 | style: `'N'` normal, `'L'` underline, `'F'` box |
| 3 | media: `LAB` stickers, `TUB` tube, `STU` heat-shrink |
| 1 | 0 |
| 4 | length in mm as ASCII, or `Au` for automatic. Zero-padded |
| 1 | size code, ASCII: LAB `'6'`, `'9'`, `'1'` (=12 mm); tubes `'3'`..`'6'` |
| 2 | 0, 0 |
| 4 | repeat count as 4 ASCII digits |
| 1 | 0 |
| 2 | repeat count as number |
| 2 | length in dots: `length_mm * 12` |
| 3 | 0 |
| 1 | text byte count (line 1, plus line 2 + 1 when line 2 exists) |
| 1,1 | orientation: horizontal `'0','4'`; vertical `'1','3'` |
| 1 | text size 1..6 (raw number) |
| 1 | zoom: 0 = 100%, 1 = 50% |
| 4 | repeat count as 4 ASCII digits |
| 1 | 0 |
| 3 | serial start, ASCII, zero-padded to 3 bytes |
| 1 | 0 |
| 3 | serial end, same format |
| 1 | 0 |
| n | text: ASCII as is, CJK as GBK. Line 1, then `0x1A`, then line 2 |

Text control bytes: serial mark (U+2460) becomes `0x12` (num), `0x14` (num3),
`0x16` (`A`), `0x18` (`a`). Superscript mark `0x1C`, subscript mark `0x1E`
are not implemented yet.

## Not done yet

- Reply format of the printer (status, error, out of tape, job done).
- Electrical symbols (private-use characters U+E001..U+E059).
  Superscript/subscript is not needed: app 1.5.5 rejects it on the LK-300B.
- Proof on hardware that the record layout above is exact.
  Compare `lmarker encode` output with a capture of the vendor app (Android
  "Bluetooth HCI snoop log") for the same label. Any difference is a bug in this document.

## Hardware observations (LK-300B, 3.0 mm plain tube, app job format)

Tested with `lmarker` on Linux/BlueZ. Lengths are measured by hand (about +-1 mm).

- Link: chunks of 20 bytes, confirmed writes. The status request (`01 23`) gives the reply `00`.
  The printer sends no other notification, also not at the end of a job.
- Defaults that work: media `TUB`, size `3.0`. Media `LAB` 12 mm gave blank and cut-off output.
- Sequence on the tube: lead (handle), half cut, text, full cut. The last text has no full cut.
- Header byte 4 (`--copies`) repeats the **whole job**. Each copy has its own lead (32 mm, the first one 51-60 mm).
- The per-label repeat (`--repeat-each`, `repeat` column) prints the repeats one after the other.
  There is one lead for the job. This is the same as the vendor app.
- Cut mode `L` ("split line") prints a mark and does not cut. `C` ("half cut") gives the half cut and the full cut above.
- Text `ABC123`, size 3, letter space 0, automatic length: 19 mm. With letter space 10: 24 mm.
- Fixed length 20 mm printed 18-19 mm.
- First lead: 60 mm with automatic length. 51 mm with fixed length 20 mm.
  The lead also varies a little from print to print (user report), so single runs are
  not enough to show a cause. Repeat each test at least twice before you draw a conclusion.
  The change from 60 to 51 mm may be noise. `--length-adjust` (0 or -10) gave the same 51 mm.

## Job size limit

Test: labels `01`..`N`, `--repeat-each 2`, `--length 10`, one job each. Each label record is 57 bytes
(58 bytes when the text has 3 characters). Job size = 14 + the sum of the records.

| Labels | Job bytes | Result |
|---|---|---|
| 100 - 284 | 5715 - 16387 | prints |
| 287, 290, 300, 1000 | 16561, 16735, 17315, 57916 | printer hangs ("processing data" on its screen), cancel key has no effect |

- The limit is between 16387 and 16561 bytes. 16384 (16 KiB) is still possible: 16387 bytes is
  16374 bytes without the 13-byte header and the final `E`. A test with jobs of 16384 / 16385 bytes
  of records would settle it.
- The vendor app refuses jobs above 10000 bytes (`createBTCode().size() <= 10000`).
- It is not known if the limit counts bytes or printed pieces (labels x repeat). Test: 287 labels with
  `--repeat-each 1` has the same bytes and half the pieces.
- `lmarker` splits a larger label list into jobs of at most 10000 bytes and waits for an idle printer
  before each later job. Each job has its own lead.
- A job sent while the printer prints is accepted when it is small (2374 bytes). The printer printed it afterwards.

## Printer messages (from a 18-job test, jobs cancelled on the printer)

- `00` (1 byte): reply to the status request `01 23` when the printer is idle.
- The printer does **not** reply to a status request while it prints. It answers later, after the job ends,
  in one burst of `00` bytes (one for each request).
- `50 72 69 6e 74 20 4f 76 65 72` = ASCII `Print Over`. Sent when a job ends. It was also sent after
  the user cancelled a job on the printer. Not yet checked: a job that ends without a cancel.
- `lmarker` waits for `Print Over` after each job before it sends the next one.

## Job size limit, update

- 285 labels (16445 bytes) hang the printer. 284 labels (16387 bytes) print.
- Record data (job bytes minus the 13-byte header and the final `E`) is 16373 bytes for 284 labels
  and 16431 bytes for 285 labels. This fits a limit of 16384 bytes of record data exactly.
  A limit of 284 labels fits too. A test with different label sizes can separate the two.
- `lmarker` now splits at 16000 bytes (the largest job that worked is 16387).

## Lead (handle) length

- Header bytes 9-10 ("left/right" offset) are 384 for the LK-300B. At 12 dots per mm this is 32 mm.
  The lead after the first label of a copy was 32 mm in the tests.
  The first lead of a job is longer (50 mm in the 18-job test, 51-60 mm before).
- Tested: the header offset (`--cut-shift`) does not set the lead. See the calibration table.

## More printer messages and failure states

- `52 69 62 62 6f 6e 4f 76 65 72` = ASCII `RibbonOver`. It comes at the end of a job **instead of** `Print Over`
  when the cartridge chip counter (LM312B cartridge, ribbon from an LM33B(C)) says "used up".
  The print is good in that case (user report). `lmarker` treats it as a job end and shows a warning.
  The vendor app has no code for this message.
- The printer has an online mode ("联机" key). It accepts data over Bluetooth at any time, but it
  prints only in online mode. The screen then shows "请操作APP" (operate the app). The status reply `00` does
  not show the mode.
- A job that is cut off during the send (Ctrl-C) leaves the printer on "正在处理数据..." (processing data).
  The cancel key does not help. The job header states the total length, so the printer waits for the rest.
  `lmarker` now finishes the send on the first Ctrl-C. No software reset is known.
- A job larger than the limit (see above) gives the same state.

## Calibration values (header bytes 9-12)

Names are from the app's resource strings (Chinese text in brackets). Results are user measurements.

| CLI option | Header | App name | Result |
|---|---|---|---|
| `--cut-shift MM` (raw, expert mode: `--left-right DOTS`) | bytes 9-10 = 384 + 12 * MM | Center adjustment (打印内容左右调整) | Moves the **cuts** along the tube against the text. -10 mm: first half cut 10 mm earlier, text did not move. Default 0 is perfect for the LK-300B. The handle length does not change. |
| `--length-adjust PERCENT` | byte 11 = value + 20 | Length revise (套管长度校正) | Percent change of the label length. -10 gave 18 mm for a 20 mm label. Text size does not change. Centered text stays centered. The handle does not change. Confirmed as a percentage by the user. |
| `--up-down N` | byte 12 = value * 10 + 30 | Height adjustment (打印内容上下调整) | Moves the text across the tube (1.5 moved it "up"). Unit not measured. The app range is -3.0..3.0 in steps of 0.1. |

- The handle is 50 mm for the first set of a job and 32 mm for each later set (`--copies`). It does not change with
  `--length`, `--align`, or the three values above. No job value for the handle is known.
- `--copies N` prints the whole set N times, with a handle for each set. `--repeat-each N`
  prints each label N times in a row, with one handle.

## Text and fonts

- The vendor app accepts only: ASCII 0x20..0x7E without the backtick, Chinese characters U+4E00..U+9FA5,
  symbols U+E001..U+E059 (electrical symbols), and the serial mark. The message "The characters only
  supports half width" shows this. `lmarker` refuses all other characters unless `--unsafe-text` is set.
- Test: a label with the full-width plus U+FF0B (GBK `A3 AB`) made the printer hang on "正在打印中..." (printing).
  A normal `+` prints. There is no full-width form in the allowed set. Use the ASCII symbol.
- Simplified Chinese prints. Traditional Chinese prints wrong characters. Probable cause: the printer font
  has only GB2312, and the app sends GBK. `lmarker` refuses a character that is not in GB2312.
- The app has no command for fonts or bitmaps. The only text options are style (`N`, `L`, `F`) and size 1-6.
  No way to load a font is known.

## RibbonOver and Print Over (new cartridge LM31B(C), jobs of one label)

User runs, in order. Text `ABC 123` (ASCII) and `繁体字` (Chinese, all in GB2312).

| Text | Print Over | RibbonOver | Of the RibbonOver runs: 4 s | 8-12 s |
|---|---|---|---|---|
| ASCII | 5 | 0 | 0 | 0 |
| Chinese | 9 | 10 | 3 | 7 |

- Normal jobs take 8 s or more. Three jobs ended after **4 s**. All three ended with `RibbonOver` and
  (two certain, one probable) the tube was not printed.
- `RibbonOver` after 8 s or more: the label was printed (user report).
- With the old cartridge (counter used up), ASCII jobs also ended with `RibbonOver`. With the new cartridge,
  only Chinese jobs do. Cause not known. Idea to test: more printed dots (denser text) give `RibbonOver`.
  Test file `examples/dense.txt` (`W#W#W#`) and `test-scripts/job_matrix.py`.
- After `RibbonOver` no `Print Over` followed within 5 s (`--ribbon-grace`, 3 runs).

### Update: matrix test (12 jobs, new cartridge) and old cartridge

- Old cartridge (LM312B body, LM33B(C) ribbon grafted): `ABC 123` x2 and `a` all ended with `RibbonOver`,
  all printed. So `RibbonOver` also shows a used-up ribbon counter.
- New cartridge, order: single, chinese3, dense, repeated 4 times:
  `PO RO RO PO PO PO RO PO RO RO RO RO` (PO = Print Over, RO = RibbonOver).
  ASCII jobs gave `RibbonOver` too (single 2 of 4, dense 3 of 4, Chinese 2 of 4). The same job gives
  both messages. **So the earlier idea "only Chinese gives RibbonOver" is wrong.**
- The only 4 s job in the matrix (#11) was Chinese, and it did not print. All four 4 s jobs seen so far
  (chinese2, chinese3 x3) are Chinese. No ASCII job (13 runs) was fast. Not proven: 4 of about 24 Chinese runs.
- Ideas for the fast failure: the Chinese text is as long as the label (about 19-20 mm at size 3 for 3 characters),
  so a longer `--length` may help; or a problem of the printer with Chinese glyphs.

### Cause of the fast failures: the ribbon check

Four more test runs (54 jobs in all) and the printer screen:

- A job that ends after 3.9-4.7 s did not print. Every printed job took 8.0 s or more. No job is in between.
- On the screen, at the same time: "色带无效" (ribbon invalid) or "色带和机器不匹配 取出色带"
  (ribbon and machine do not match, remove the ribbon). So the printer checks the cartridge chip at the
  start of a job. The check fails about one time in four (13 of 54 jobs), with the new cartridge as well.
- The text does not matter. Failures: dense ASCII 0 of 6, `ABC 123` 1 of 6, `a` 7 of 24, `繁体字` 5 of 18,
  also with `--length 30`. The font is monospaced, so 3 Chinese characters are as wide as 3 ASCII characters:
  the idea of a text that is too long for the label is wrong.
- The failed job ends with `RibbonOver`. A job that is sent again at once is accepted (the next job in the
  test series printed). A job with `RibbonOver` after 8 s or more printed.
- `lmarker print` sends such a job again (`--retry`, default 3). The test for "rejected" is: `RibbonOver` in
  less than `--fail-time` seconds (default 6.5).
- Not known: why the check fails. See the next section.

### More data on the ribbon check (a.txt, 12 jobs back to back, and 6 jobs by hand)

- Failed jobs ended after 3.9-5.9 s (one job 5.9 s), good jobs after 8.0 s or more. `--fail-time` is now 7 s.
- 5 of 12 back-to-back jobs failed. By hand (10 s or more between jobs): 1 of 6. Not enough to say
  that the time between jobs matters. `test-scripts/job_matrix.py --gap SEC` can test it.
- `RibbonOver` after 8-9 s: the tube printed, and no `Print Over` followed in 30 s (`--ribbon-grace 30`).
  So `RibbonOver` is a second kind of end message for a good job.
- The cartridge has no electrical contacts. The chip is read without wires (RFID or NFC). Then a random read
  error fits, and so does a firmware fault in the printer. A control test is open: print 12 single labels
  with the vendor app and count the errors on the screen. If the app has them too, our job is not the cause.
