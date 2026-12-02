# rawrshak

Put your own images on a **Gootus SL016 "Shining Mask"** LED mask, inspired by
[Hacking an LED mask with mitmproxy](https://www.steele.blue/hacking-led-mask-mitmproxy/).

That post swapped GIFs the mask's app downloaded. This mask's app (**Shining Mask**,
`cn.com.heaton.shiningmask`) works differently: it sends raw RGB images straight to the mask over
Bluetooth LE, using a protocol others have already reverse-engineered. So this repo:

1. **Reproduces the research**: captures and decrypts the app's Bluetooth traffic. It can also patch the app and
   run mitmproxy to see its HTTP traffic, as in the article.
2. **Backs up** the DIY images on your mask, so you can roll back.
3. **Uploads your own images and GIFs** directly from your PC.

Built for **WSL2 on Windows**. WSL2 has no Bluetooth, so the Bluetooth and mitmproxy parts run with Windows
Python (`uv.exe`), called from WSL by `scripts/win.sh`. Everything else runs in WSL.

## Quick start

```bash
make deps          # apt packages + uv; tells you what to winget on Windows (adb, uv)
make packages      # Python envs (WSL + Windows) + apktool
make test          # offline tests
make scan          # find the mask (close the phone app first), saves mask.toml
make check         # test the connection
```

### 1. Back up first

The mask has no command to read images back. Instead, `make backup` records the app re-sending your DIY images
(through Android's Bluetooth HCI snoop log) and rebuilds them from that capture:

```bash
make backup        # guided; writes backups/<ts>/ and backups/latest
make list-backups
```

### 2. Figure out the display size

The SL016's pixel size isn't published. After a capture, `make snoop-decode` prints each DIY upload's byte count
and the width × height pairs that fit it. Then:

```bash
make size                    # SL016 default: 46x58, column order; other masks: W=.. H=.. ORDER=row|col
make calibrate               # shows red/green/blue/white corners; fix flip_x/flip_y/order in mask.toml if wrong
```

### 3. Upload

```bash
make upload IMG=images/rorschach.gif   # GIF frames go into consecutive slots, then play
make play SLOTS="3 4 5"
make light N=80
```

`upload` refuses to run until a backup exists. Pass `FORCE=1` to skip that check.

### Inkblots

`make inkblot` generates a looping, symmetric Rorschach inkblot sized for the mask. Every run
is different unless you pass a seed, and each run prints the seed it used.

```bash
make inkblot                      # writes images/inkblot.gif + images/inkblot.preview.png
make inkblot SEED=4 UPLOAD=1      # a specific blot, sent straight to the mask
make inkblot COLOR=ff2000         # coloured ink
make inkblot INVERT=1             # dark ink on lit "paper", like the comic (very bright, heavy on battery)
make inkblot MORPH=0.35           # how much it changes over the loop: 0.2 subtle ... 1.5 wild (default 0.6)
make inkblot FRAMES=6             # fewer frames = bigger steps (default 10; up to 20 with make animate)
make speed N=5                    # experimental: may change how fast the mask cycles DIY frames
```

Save the ones you like (stored in `inkblots.json`, which is committed):

```bash
make inkblot-save BLOT=spooky     # save the blot you just generated
make inkblot SAVE=spooky          # or generate + save in one go
make inkblot BLOT=spooky          # regenerate a saved one (add MORPH=, COLOR=... to tweak it)
make inkblots                     # list saved ones
```

### Smooth animation (`make animate`)

The mask plays uploaded DIY images slowly, and it can play at most 10 in a loop. `make animate`
uploads up to 19 frames once, then switches between them from your PC at a steady frame rate,
much closer to the built-in animations. It needs the PC to stay connected, and stops on Ctrl+C,
returning the mask to its normal loop.

```bash
make inkblot FRAMES=19 ANIMATE=1  # new blot, uploaded and played
make animate FPS=12 LIGHT=80      # replay without re-uploading; dimmer = less column flicker
make animate IMG=images/x.gif SECONDS=30
make animate REUPLOAD=1           # if the phone app changed the slots
```

Which frames are on which slot is tracked in `mask-state.json` (local only), since the mask can't
report it. The actual frame rate is printed every 5 seconds. Over Bluetooth from a PC the ceiling is about
13-18 fps and it wobbles, so pick a rate it can hold steadily (default 10). When you stop, the mask keeps
looping 10 evenly spaced frames on its own, as an offline fallback.

### 4. Roll back

```bash
make restore                   # delete all DIY images, re-upload backups/latest
make restore BACKUP=backups/20261027-221800
make reset                     # just delete all DIY images
```

## Research targets

| | |
|---|---|
| `make snoop-howto` | phone steps for enabling the Bluetooth HCI snoop log |
| `make snoop-pull` | `adb bugreport` → `captures/<ts>/btsnoop_hci.log` |
| `make snoop-decode` | decrypted command timeline (`LIGHT`, `IMAG`, `DATS`, `PLAY`…) and image sizes |
| `make wireshark` | open the capture in Windows Wireshark |
| `make pull-apk patch-apk install-patched` | make the app trust user CAs (apktool + re-sign) |
| `make cert` | create the mitmproxy CA and push it to the phone |
| `make sniff-http` | mitmweb on Windows; logs every request to `captures/http-*.log`. Add `SWAP_GIF=x.gif` for the article's GIF swap |
| `make install-original` | put the store app back |

If the patched app still rejects mitmproxy (certificate pinning), try
[apk-mitm](https://github.com/shroudedcode/apk-mitm) or Frida.

## Protocol cheat sheet

- **GATT:** commands go to `d44bc439-…9600`, notifications come on `…9601`, and image data goes to `…960a`.
- **Commands:** each is a 16-byte block (`<len><ASCII name><args>`, zero-padded) encrypted with **AES-128-ECB**
  under a fixed key shared by every mask (`mask/protocol.py`).
- **Upload:** `DATS <size:2><slot:2><1>` → `DATSOK`, then 100-byte packets `<n+1><counter><n≤98 RGB bytes>`,
  each acked with `REOKOK`, then `DATCP <unix time:4>` → `DATCPOK`.
- **Other commands:** `CHEC` (documented as the DIY count, but an SL016 always answers `0x22`), `PLAY <n><slots…>`, `DELE <n><slots…>`, `IMAG <n>`, `ANIM <n>`,
  `LIGHT <n>`.

## Layout

```
Makefile              entry points (`make` lists them)
mask/protocol.py      encryption, command builders, upload packets, response parsing
mask/ble.py           bleak client (scan, check, upload, play, delete)
mask/cli.py           `python -m mask ...`
mask/snoop.py         btsnoop → ATT → decrypted timeline + reassembled images
mask/image.py         image/GIF ↔ raw mask bytes, test pattern
addons/sniff.py       mitmproxy logger (+ optional GIF swap)
scripts/              win.sh (Windows uv), backup.sh, snoop_pull.sh, patch_apk.sh
masks/                saved settings for each mask we've calibrated (copy one to mask.toml)
mask.toml             per-mask settings, not committed (created by make scan / make size;
                      see mask.toml.example). Those targets rewrite the whole file,
                      so comments you add to it are lost.
```

## Credits

The protocol work is by others:
[BrickCraftDream/Shining-Mask-stuff](https://github.com/BrickCraftDream/Shining-Mask-stuff/blob/main/ble-protocol.md),
[BishopFox/shining-mask](https://github.com/BishopFox/shining-mask),
[GoneUp/mask-go](https://github.com/GoneUp/mask-go),
[shawnrancatore/shining-mask](https://github.com/shawnrancatore/shining-mask).
Only use this on masks you own.
