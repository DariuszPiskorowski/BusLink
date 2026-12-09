# buslink (host package)

Python host library, command-line tool (`buslink`) and Qt desktop app (`buslink-gui`)
for the BusLink CAN/LIN USB interface. The package includes a built-in simulator
(`sim://`) that speaks the real wire protocol, so it works without hardware.

```sh
pip install .            # library + CLI
pip install .[gui]       # + Qt desktop app (PySide6)
buslink info             # talks to the simulator by default
```

Project documentation, protocol specification, installation notes and licences are in
the BusLink repository root (`README.md`, `docs/`, `LICENSE`, `THIRD_PARTY_NOTICES.md`).
