# ShackPanel

Remote control for Icom radios, with a panel in your web browser that looks like the front of a radio.
Tuning, waterfall, sound, memory banks and the everyday receive controls, on a PC, Mac, tablet or phone.

![The panel, showing the built-in pretend radio](docs/panel.png)

**This version is receive only.** There is no transmit command in the program.

| Radio | By USB | By its network socket |
|---|---|---|
| IC-7610 | Working | New, tested so far only against a pretend radio |
| IC-9700 | Working (waterfall not yet tried) | New, tested so far only against a pretend radio |
| IC-7300MK2 | Not yet tried on a real one | Not yet tried on a real one |

## Windows

Needs [Python 3.11 or newer](https://www.python.org/downloads/). In the ShackPanel folder:

    py -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt

Then double-click `ShackPanel.cmd`. The panel opens at http://localhost:8610. Close the black window to stop.
Add `--demo` (`.venv\Scripts\python -m shackpanel --demo`) to try it with a pretend radio.

## Mac

There is nothing to download first.

1. Open **Terminal**: press Cmd and Space together, type `terminal`, press Return.
2. Copy this whole line, paste it into Terminal and press Return:

       curl -L https://github.com/g0fqb/shackpanel/archive/refs/heads/main.tar.gz | tar xz -C /tmp && bash /tmp/shackpanel-main/mac/install.sh

3. Wait for **Done**, a minute or two the first time. There are now two new icons on the Desktop.
4. Double-click **ShackPanel add radio** and answer its questions to set up a radio on the network.
5. Double-click **ShackPanel**. The panel opens in your browser. Keep the Terminal window open while you use it.

To update later, do steps 1 to 3 again. Your radios and memories are kept.

## Connecting a radio

- **USB:** found automatically. Close other programs that use the radio's COM port first. For a waterfall, set the
  radio's *CI-V USB Baud Rate* to Auto.
- **Network socket:** on the radio, turn on *Network Control* and set a network user and password. Then run
  `AddRadio.cmd` (Windows) or *ShackPanel add radio* (Mac). The password is kept in `config.json` on that computer, unencrypted.

## Opening the panel from other devices

Run `SetPassword.cmd`. Until then the panel only answers the computer it runs on. The link is plain HTTP, so use it
on your own network or through a VPN, not directly on the internet.

## Planned

Setup page with named users, proper MAIN and SUB, Raspberry Pi version, transmit, and sharing COM ports and sound with other PCs.

## Tests

    .venv\Scripts\python -m unittest tests.test_panel

MIT licence. The network link builds on packet layouts documented by icom-lan: see [THIRD_PARTY.md](THIRD_PARTY.md).
