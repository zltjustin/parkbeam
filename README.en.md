# ParkBeam · Parking availability and guidance displays

[中文](README.md) · [MIT license](LICENSE) · [Example settings](core/example_policy.py)

ParkBeam is a Python, FastAPI and SQLite reference project for parking guidance displays. Use a virtual LED panel to try layouts and simulated delivery outcomes without a controller, a device account or an upstream feed. The interface is in Chinese.

![Display editor with a simulated 48 × 32 LED matrix](docs/display.png)

## Run locally

Use Python 3.12. From the repository root, create a virtual environment with `python -m venv .venv`. Activate it with `.\.venv\Scripts\Activate.ps1` in Windows PowerShell or `source .venv/bin/activate` on macOS and Linux.

```sh
python -m pip install -r core/requirements.txt
python -m lot_preview.server
```

Open the [loopback demo](http://127.0.0.1:28088/). Choose a temporary username and a password of 12–128 characters. Stop the service with Ctrl+C. The default demo keeps sign-in state and business data only for the session.

## Try the demo

1. Open **屏幕参数测试** (Display test). Select virtual panel A, enter three digits and change the font size to check the fit.
2. Choose **模拟发送** (Simulate delivery) and inspect the recorded outcome. Change the simulated response and compare the results.
3. Use **停车场管理** (Parking lots) to simulate an availability change. Open **运行概览** (Overview) to see the difference from the previous event.

![Overview showing five synthetic parking lots](docs/overview.png)

The demo provides five synthetic lots, four virtual device records and three preset panels. The upstream connection indicator stays offline by design.

## Architecture

```mermaid
flowchart LR
    subgraph Demo["Loopback demo"]
        UI["Browser"] --> App["FastAPI"]
        App --> DB[("Temporary SQLite")]
        App --> Panel["Virtual panels and receipts"]
        Panel --> DB
    end
    subgraph Reference["Independent reference modules"]
        Event["Sample event"] --> Check["Deduplication and ordering"]
        Check --> Snap[("Latest state and snapshots")]
        Snap --> Plan["Binding and dispatch rules"]
        Plan --> Render["Local render object"]
        Snap -.-> Backup["Backups and consistency checks"]
    end
```

The [demo server](lot_preview/server.py) and [virtual displays](lot_preview/display.py) run separately from the reference modules. Explore [event ingestion](core/ingress.py), [snapshots](receive_snapshot.py), [dispatch](lot_preview/publisher.py), [device configuration](lot_preview/field.py), [backup rotation](core/backup_inbox.py) and [health checks](core/process_guard.py).

[Sample policies](core/example_policy.py) include a 10-second automatic dispatch interval, an 8 GiB backup budget and five daily recovery points. Manual preview actions are independent of the dispatch interval. The [adapter](lot_preview/publish_vendor.py) builds local objects only. The supervisor CLI is observation-only. The Linux units and extended management views are examples, not a deployment bundle.

## Tests

```sh
python -m unittest
python -m unittest tests.test_local_preview
python -m unittest tests.test_publication tests.test_process_guard
```

Run all tests with the first command or use the focused suites below it. No running server is required. Contribute synthetic fixtures only. Exclude credentials, real device details, operational records and backups.

## License

[MIT](LICENSE).
