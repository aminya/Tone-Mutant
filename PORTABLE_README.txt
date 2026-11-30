TONE MUTANT — WINDOWS X64 PORTABLE

Extract the entire ZIP into a writable folder and open ToneMutant.exe.
Keep the _internal folder next to the executable. Python is not required to run it.

The interface defaults to English. Choose English, Español or فارسی in Settings;
restart the application to apply the saved setting.

FIRST USE
1. Connect and turn on the keyboard over USB MIDI.
2. Open Settings from the toolbar, File menu or with Ctrl+, and choose the synthesizer model and MIDI ports.
3. For CT-X models, confirm and press F5 to synchronize. Settings are saved in config.cfg.
4. Use Ctrl+S and Ctrl+O to save and open JSON files. In WK-6500 mode these are control snapshots.

KEYBOARD ACCESS
Tab / Shift+Tab: move between controls. Arrow keys: change values or selections.
Enter: confirm a number. F6 / Shift+F6: move between major areas.
F8: focus the latest status message. Escape returns to the previous control.
Alt: access menus. See fuentes/ACCESSIBILITY.md for the full shortcut list.

EXPERIMENTAL FEATURES
Enable Expert Mode in Settings and restart to show the Experimental tab, which contains
readings, snapshots, and controls under investigation.
The read-only JSON inspection tab also requires Expert Mode; JSON file open and save do not.
Initial readings are historical captures, not necessarily the current instrument state.
Experimental editing is disabled until explicitly enabled; unidentified addresses are read-only.
CT-X800 TON export remains experimental.
WK-6500 live controls, TN7/DS7 editing, MIDI diagnostics, and opaque transfers are experimental.
TN7/DS7 compatibility and checksums are not verified on WK-6500; preserve original files.

WK-6500 DIAGNOSTICS
Open PowerShell in this folder. No Python installation is required for the diagnostic executable:
  .\ToneMutant-WK6500-Diagnostics.exe --help
  .\ToneMutant-WK6500-Diagnostics.exe probe --list
  .\ToneMutant-WK6500-Diagnostics.exe probe --help
See fuentes/docs/WK6500.md for identity, read-only discovery, metadata and backup/restore instructions.

INCLUDED FILES
config.cfg: local model and MIDI port settings.
ToneMutant-WK6500-Diagnostics.exe: standalone console diagnostics.
fuentes: source code, tests, and documentation.
licencias and LICENSE.md: component licenses and notices.

Automated checks and the packaged startup self-test use simulated MIDI devices. They do
not validate physical MIDI communication or screen-reader use. See fuentes/README.md
for current build instructions and fuentes/ACCESSIBILITY.md for verification limits.
