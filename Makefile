# rawrshak: custom images on a Shining Mask (Gootus SL016) LED mask.
# Run `make` for the list of targets. See README.md for the walkthrough.

SHELL := bash
.DEFAULT_GOAL := help
.ONESHELL:
.SHELLFLAGS := -eu -o pipefail -c

APP_PKG    ?= cn.com.heaton.shiningmask
ADB        ?= adb.exe
UV         ?= $(shell command -v uv 2>/dev/null || echo $(HOME)/.local/bin/uv)
WIN        := scripts/win.sh
MASK       := $(WIN) run --no-dev python -m mask
APKTOOL_V  ?= 2.9.3
PROXY_PORT ?= 8080
WIRESHARK  ?= /mnt/c/Program Files/Wireshark/Wireshark.exe
TS         := $(shell date +%Y%m%d-%H%M%S)
LOG        ?= captures/latest/btsnoop_hci.log
IMG        ?=
SLOT       ?= 0
BACKUP     ?= backups/latest
FORCE      ?= 0
export ADB

# adb.exe needs Windows paths
winpath = $(if $(filter %.exe,$(ADB)),"$$(wslpath -w $(1))",$(1))

##@ Setup
.PHONY: help deps packages test

help: ## Show this help
	@awk 'BEGIN {FS = ":.*##"} /^##@/ {printf "\n\033[1m%s\033[0m\n", substr($$0, 5)} \
	  /^[a-zA-Z_-]+:.*##/ {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

deps: ## Install system deps (apt, uv) and check Windows-side tools
	sudo apt-get update -qq || echo "warning: apt-get update had errors (unrelated repos?); installing anyway"
	sudo apt-get install -y openjdk-17-jre-headless zipalign apksigner unzip curl
	command -v uv >/dev/null || [ -x $(HOME)/.local/bin/uv ] || curl -LsSf https://astral.sh/uv/install.sh | sh
	missing=0
	command -v uv.exe  >/dev/null || { echo "Windows: winget install astral-sh.uv"; missing=1; }
	command -v $(ADB)  >/dev/null || { echo "Windows: winget install Google.PlatformTools (then reopen WSL)"; missing=1; }
	[ -x "$(WIRESHARK)" ] || echo "(optional) Windows: winget install WiresharkFoundation.Wireshark"
	if [ $$missing = 0 ]; then echo "deps OK"; else echo "Linux deps OK; install the Windows tools above, then rerun make deps"; exit 1; fi

packages: tools/apktool ## Install Python packages (WSL + Windows) and apktool
	$(UV) sync
	$(WIN) sync --no-dev --group mitm

tools/apktool:
	mkdir -p tools
	curl -fsSL -o tools/apktool.jar \
	  https://github.com/iBotPeaches/Apktool/releases/download/v$(APKTOOL_V)/apktool_$(APKTOOL_V).jar
	printf '#!/bin/sh\nexec java -jar "$$(dirname "$$0")/apktool.jar" "$$@"\n' > $@
	chmod +x $@

test: ## Run offline tests (protocol, image, snoop decoding)
	$(UV) run pytest -q

##@ Research: Bluetooth (what the app sends the mask)
.PHONY: snoop-howto snoop-pull snoop-decode wireshark

snoop-howto: ## How to capture the app's Bluetooth traffic on the phone
	@cat <<-'EOF'
	1. Settings > About phone > tap "Build number" 7x to enable Developer options.
	2. Developer options > "Enable Bluetooth HCI snoop log" > Enabled (NOT Filtered).
	3. Toggle Bluetooth off/on so a fresh log starts.
	4. Use the Shining Mask app: change images, send a DIY image, etc.
	5. Plug the phone in (USB debugging on) and run: make snoop-pull snoop-decode
	EOF

snoop-pull: ## Pull btsnoop_hci.log off the phone into captures/<ts>/
	scripts/snoop_pull.sh captures/$(TS)
	ln -sfn $(TS) captures/latest

snoop-decode: ## Decode a snoop log: decrypted command timeline + image sizes (LOG=...)
	$(UV) run python -m mask.snoop $(LOG)

wireshark: ## Open the snoop log in Windows Wireshark (LOG=...)
	"$(WIRESHARK)" "$$(wslpath -w $$(readlink -f $(LOG)))" &

##@ Research: HTTP (the article's mitmproxy approach)
.PHONY: pull-apk patch-apk install-patched install-original cert sniff-http

pull-apk: ## Pull the app's APK(s) from the phone into apk/original/
	mkdir -p apk/original
	paths=$$($(ADB) shell pm path $(APP_PKG) | tr -d '\r' | sed 's/^package://')
	[ -n "$$paths" ] || { echo "$(APP_PKG) not installed on phone"; exit 1; }
	for p in $$paths; do $(ADB) pull "$$p" $(call winpath,apk/original/$$(basename $$p)); done
	ls -l apk/original

patch-apk: tools/apktool ## Patch the APK to trust user CAs (mitmproxy) and re-sign
	[ -n "$$(ls apk/original/*.apk 2>/dev/null)" ] || { echo "run make pull-apk first"; exit 1; }
	scripts/patch_apk.sh apk/original apk/patched

install-patched: ## Replace the store app with the patched one (clears app data!)
	@read -r -p "This uninstalls $(APP_PKG) (DIY images saved in the app are lost; run make backup first). Continue? [y/N] " a; [ "$$a" = y ]
	$(ADB) uninstall $(APP_PKG) || true
	$(ADB) install-multiple $$(for f in apk/patched/*.apk; do echo $(call winpath,$$f); done)

install-original: ## Reinstall the original, unpatched app
	$(ADB) uninstall $(APP_PKG) || true
	$(ADB) install-multiple $$(for f in apk/original/*.apk; do echo $(call winpath,$$f); done)

cert: ## Generate the mitmproxy CA (Windows) and push it to the phone's Downloads
	$(WIN) run --no-dev --group mitm python -c "import os; from mitmproxy.certs import CertStore; \
	  CertStore.from_store(os.path.expanduser('~/.mitmproxy'), 'mitmproxy', 2048)"
	mkdir -p certs
	home=$$(cd /mnt/c && cmd.exe /c "echo %USERPROFILE%" 2>/dev/null | tr -d '\r')
	cp "$$(wslpath "$$home")/.mitmproxy/mitmproxy-ca-cert.cer" certs/
	$(ADB) push $(call winpath,certs/mitmproxy-ca-cert.cer) /sdcard/Download/ || true
	@echo "On the phone: Settings > Security > Encryption & credentials > Install a certificate > CA certificate > Download/mitmproxy-ca-cert.cer"

sniff-http: ## Run mitmweb on Windows and log the app's HTTP(S) traffic (SWAP_GIF=x.gif to replay the article)
	ip=$$(powershell.exe -NoProfile -Command "(Get-NetIPConfiguration | ? { \$$_.IPv4DefaultGateway -and \$$_.NetAdapter.Status -eq 'Up' } | select -First 1).IPv4Address.IPAddress" | tr -d '\r')
	echo "Phone Wi-Fi > Proxy > Manual: host $$ip port $(PROXY_PORT)   (allow Python through Windows Firewall if asked)"
	echo "Web UI: http://127.0.0.1:8081   Log: captures/http-*.log"
	$(WIN) run --no-dev --group mitm mitmweb --listen-host 0.0.0.0 --listen-port $(PROXY_PORT) -s addons/sniff.py

##@ Mask control (Bluetooth via Windows)
.PHONY: scan check size calibrate light imag anim play speed

scan: ## Find the mask and save its address to mask.toml
	$(MASK) scan

check: ## Test the Bluetooth connection to the mask
	$(MASK) check

size: ## Set display size (default: SL016, 46x58 portrait, column order): make size [W=46 H=58 ORDER=col]
	$(UV) run python -m mask size $(or $(W),46) $(or $(H),58) --order $(or $(ORDER),col)

calibrate: ## Upload a test pattern to confirm size/orientation, then delete it
	$(MASK) calibrate

light: ## Brightness: make light N=80
	$(MASK) light $(N)

imag: ## Show built-in image: make imag N=5
	$(MASK) imag $(N)

anim: ## Play built-in animation: make anim N=3
	$(MASK) anim $(N)

play: ## Play DIY slots: make play SLOTS="1 2 3"
	$(MASK) play $(SLOTS)

speed: ## EXPERIMENTAL: send SPEED N (0-255); documented for text, may change DIY playback speed
	$(MASK) speed $(N)

##@ Make images
.PHONY: inkblot inkblot-save inkblots

inkblot: ## Generate images/inkblot.gif (FRAMES MORPH SEED COLOR INVERT=1, BLOT=saved, SAVE=name); UPLOAD=1 / ANIMATE=1 sends it
	$(UV) run python -m mask.inkblot $(if $(FRAMES),--frames $(FRAMES)) $(if $(MORPH),--morph $(MORPH)) \
	  $(if $(SEED),--seed $(SEED)) $(if $(COLOR),--color $(COLOR)) $(if $(filter 1,$(INVERT)),--invert) \
	  $(if $(BLOT),--name $(BLOT)) $(if $(SAVE),--save $(SAVE))
	$(if $(filter 1,$(UPLOAD)),$(MAKE) upload IMG=images/inkblot.gif)
	$(if $(filter 1,$(ANIMATE)),$(MAKE) animate IMG=images/inkblot.gif)

inkblot-save: ## Save the last inkblot's settings as a favorite: make inkblot-save BLOT=spooky
	[ -n "$(BLOT)" ] || { echo "usage: make inkblot-save BLOT=<name>"; exit 1; }
	$(UV) run python -m mask.inkblot --save-last $(BLOT)

inkblots: ## List saved inkblots
	$(UV) run python -m mask.inkblot --list

##@ Backup / upload / rollback
.PHONY: backup list-backups upload animate reset restore

backup: ## Guided backup of the mask's DIY images (via snoop capture)
	scripts/backup.sh

list-backups: ## List backups
	for d in backups/*/; do [ -f $$d/manifest.json ] && printf '%s  %s images\n' $$d \
	  $$(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))['images']))" $$d/manifest.json); done || true

upload: ## Upload an image/GIF (resumes; REUPLOAD=1 sends all): make upload IMG=images/x.png [SLOT=n]
	[ -n "$(IMG)" ] || { echo "usage: make upload IMG=images/foo.png"; exit 1; }
	[ -e backups/latest ] || [ "$(FORCE)" = 1 ] || { echo "No backup yet. Run make backup first (or FORCE=1)."; exit 1; }
	$(MASK) upload $(IMG) --slot $(SLOT) $(if $(filter 1,$(REUPLOAD)),--reupload)

animate: ## Upload frames once, then play them from this PC: make animate [IMG=images/inkblot.gif FPS=10 LIGHT=80 SECONDS=0 REUPLOAD=1]
	[ -e backups/latest ] || [ "$(FORCE)" = 1 ] || { echo "No backup yet. Run make backup first (or FORCE=1)."; exit 1; }
	$(MASK) animate $(or $(IMG),images/inkblot.gif) --fps $(or $(FPS),10) --seconds $(or $(SECONDS),0) \
	  $(if $(LIGHT),--light $(LIGHT)) $(if $(filter 1,$(REUPLOAD)),--reupload)

reset: ## Delete ALL DIY images from the mask (slots 1-20)
	@read -r -p "Delete every DIY image on the mask? [y/N] " a; [ "$$a" = y ]
	$(MASK) reset

restore: ## Roll back: delete DIY images and re-upload a backup (BACKUP=backups/<ts>)
	b=$$(realpath --relative-to=. $(BACKUP))
	[ -f "$$b/manifest.json" ] || { echo "no backup at $(BACKUP)"; exit 1; }
	read -r -p "Replace the mask's DIY images with $$b? [y/N] " a; [ "$$a" = y ]
	$(MASK) restore "$$b"

##@ Housekeeping
.PHONY: clean

clean: ## Remove captures, patched APKs and tools (keeps backups/ and apk/original/)
	rm -rf captures apk/patched tools .pytest_cache
