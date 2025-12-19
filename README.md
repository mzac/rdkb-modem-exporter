# Videotron Helix Modem Stats for Home Assistant

Scrapes signal statistics from Videotron Helix (Technicolor CGM4331COM / XB7) cable modems and publishes them to Home Assistant via MQTT with autodiscovery.

## Features

- **Downstream Channel Monitoring**: SNR, Power Level, Frequency, Lock Status, Modulation
- **Upstream Channel Monitoring**: Power Level, Frequency, Symbol Rate, Channel Type
- **Error Tracking**: Correctable and Uncorrectable Codewords
- **Summary Sensors**: Min/Max/Avg for SNR and Power levels
- **Home Assistant Autodiscovery**: Sensors appear automatically in HA
- **Docker Support**: Easy deployment with Docker Compose

## Supported Hardware

- **Videotron Helix** modem (Technicolor CGM4331COM / XB7)
- Tested with firmware: `Prod_23.2_231009`
- Should work with similar XB7-based modems from other ISPs (Rogers, Comcast)

## Quick Start

### Option 1: Docker (Recommended)

1. **Clone or copy the files**

2. **Create your `.env` file**:
   ```bash
   cp .env.example .env
   # Edit .env with your credentials
   ```

3. **Edit `docker-compose.yml`** with your settings:
   - `MODEM_HOST`: Your modem's IP (usually `10.0.0.1`)
   - `MQTT_HOST`: Your Home Assistant IP or hostname

4. **Start the container**:
   ```bash
   docker-compose up -d
   ```

5. **Check logs**:
   ```bash
   docker-compose logs -f
   ```

### Option 2: Run Directly with Python

1. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

2. **Test the scraper**:
   ```bash
   python helix_scraper.py --password YOUR_PASSWORD --pretty
   ```

3. **Run the MQTT publisher**:
   ```bash
   python mqtt_publisher.py \
     --modem-password YOUR_MODEM_PASSWORD \
     --mqtt-host YOUR_HA_IP \
     --poll-interval 300
   ```

### Option 3: Home Assistant Add-on

Copy the files to your Home Assistant `/config` directory and run as a local add-on or use the AppDaemon integration.

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `MODEM_HOST` | `10.0.0.1` | Modem IP address |
| `MODEM_USERNAME` | `admin` | Modem login username |
| `MODEM_PASSWORD` | (required) | Modem login password |
| `MQTT_HOST` | `localhost` | MQTT broker host |
| `MQTT_PORT` | `1883` | MQTT broker port |
| `MQTT_USERNAME` | (optional) | MQTT username |
| `MQTT_PASSWORD` | (optional) | MQTT password |
| `POLL_INTERVAL` | `300` | Polling interval in seconds |
| `DEVICE_NAME` | `helix_modem` | Device name for MQTT topics |

### Command Line Arguments

```bash
python mqtt_publisher.py --help
```

## Sensors Created

### Summary Sensors
- `sensor.helix_modem_internet_status` - Internet connection status
- `sensor.helix_modem_uptime` - System uptime
- `sensor.helix_modem_wan_ip` - WAN IP address
- `sensor.helix_modem_ds_snr_min/max/avg` - Downstream SNR summary
- `sensor.helix_modem_ds_power_min/max` - Downstream power summary
- `sensor.helix_modem_us_power_min/max/avg` - Upstream power summary
- `sensor.helix_modem_uncorrectable` - Total uncorrectable codewords
- `sensor.helix_modem_correctable` - Total correctable codewords

### Per-Channel Sensors (first 4 downstream + all upstream)
- `sensor.helix_modem_ds1_snr` / `sensor.helix_modem_ds1_power`
- `sensor.helix_modem_us1_power` / `sensor.helix_modem_us2_power` / etc.

## Signal Level Reference

### Downstream
| Metric | Ideal | Acceptable | Poor |
|--------|-------|------------|------|
| SNR (dB) | > 35 | 30-35 | < 30 |
| Power (dBmV) | -7 to +7 | -10 to +10 | < -10 or > +10 |

### Upstream
| Metric | Ideal | Acceptable | Poor |
|--------|-------|------------|------|
| Power (dBmV) | 35-49 | 30-54 | < 30 or > 54 |

## Example Home Assistant Dashboard

```yaml
type: entities
title: Helix Modem Status
entities:
  - entity: sensor.helix_modem_internet_status
  - entity: sensor.helix_modem_uptime
  - entity: sensor.helix_modem_wan_ip
  - type: divider
  - entity: sensor.helix_modem_ds_snr_min
    name: DS SNR (Min)
  - entity: sensor.helix_modem_ds_snr_max
    name: DS SNR (Max)
  - entity: sensor.helix_modem_ds_power_min
    name: DS Power (Min)
  - entity: sensor.helix_modem_ds_power_max
    name: DS Power (Max)
  - type: divider
  - entity: sensor.helix_modem_us_power_avg
    name: US Power (Avg)
  - entity: sensor.helix_modem_uncorrectable
    name: Uncorrectable Errors
```

## Example Automation (Alert on Signal Issues)

```yaml
automation:
  - alias: "Alert on Modem Signal Issues"
    trigger:
      - platform: numeric_state
        entity_id: sensor.helix_modem_ds_snr_min
        below: 30
        for:
          minutes: 5
      - platform: numeric_state
        entity_id: sensor.helix_modem_us_power_max
        above: 52
        for:
          minutes: 5
    action:
      - service: notify.mobile_app
        data:
          title: "Modem Signal Alert"
          message: "Cable modem signal quality is degraded"
```

## Troubleshooting

### "Login failed" error
- Verify your modem password
- Make sure you can access `http://10.0.0.1` in a browser
- Check if the modem is in bridge mode (some features may be limited)

### Sensors not appearing in Home Assistant
- Check MQTT integration is configured in HA
- Verify MQTT broker connectivity
- Look for discovery messages in MQTT Explorer

### Session timeout issues
The modem has a 14-minute session timeout. The scraper creates a new session for each poll, so this shouldn't be an issue unless your poll interval is very short.

## License

MIT License - feel free to modify and share!

## Credits

Developed for Videotron Helix customers who want better visibility into their cable modem performance.
