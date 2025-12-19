#!/usr/bin/env python3
"""
Helix Modem Stats MQTT Publisher

Publishes modem statistics to MQTT with Home Assistant autodiscovery.
Run this as a service to continuously poll the modem and update HA sensors.
"""

import json
import time
import logging
import os
import signal
import sys
from typing import Optional

try:
    import paho.mqtt.client as mqtt
except ImportError:
    print("Error: paho-mqtt not installed. Run: pip install paho-mqtt")
    sys.exit(1)

from helix_scraper import HelixModemScraper, ModemStats

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class HelixMQTTPublisher:
    def __init__(
        self,
        modem_host: str = "10.0.0.1",
        modem_username: str = "admin",
        modem_password: str = "",
        mqtt_host: str = "localhost",
        mqtt_port: int = 1883,
        mqtt_username: Optional[str] = None,
        mqtt_password: Optional[str] = None,
        mqtt_base_topic: str = "homeassistant",
        device_name: str = "helix_modem",
        poll_interval: int = 300,  # 5 minutes default
    ):
        self.scraper = HelixModemScraper(
            host=modem_host,
            username=modem_username,
            password=modem_password
        )
        
        self.mqtt_host = mqtt_host
        self.mqtt_port = mqtt_port
        self.mqtt_username = mqtt_username
        self.mqtt_password = mqtt_password
        self.mqtt_base_topic = mqtt_base_topic
        self.device_name = device_name
        self.poll_interval = poll_interval
        
        self.mqtt_client: Optional[mqtt.Client] = None
        self.running = False
        self.discovery_sent = False
        
        # Device info for HA autodiscovery
        self.device_info = {
            "identifiers": [device_name],
            "name": "Videotron Helix Modem",
            "manufacturer": "Technicolor",
            "model": "CGM4331COM (XB7)",
            "sw_version": "Prod_23.2"
        }

    def connect_mqtt(self) -> bool:
        """Connect to MQTT broker."""
        try:
            # Use CallbackAPIVersion.VERSION2 for paho-mqtt 2.0+
            self.mqtt_client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"{self.device_name}_publisher"
            )
            
            if self.mqtt_username:
                self.mqtt_client.username_pw_set(self.mqtt_username, self.mqtt_password)
            
            # Set LWT (Last Will and Testament) for availability
            availability_topic = f"{self.device_name}/availability"
            self.mqtt_client.will_set(availability_topic, "offline", retain=True)
            
            self.mqtt_client.on_connect = self._on_connect
            self.mqtt_client.on_disconnect = self._on_disconnect
            
            self.mqtt_client.connect(self.mqtt_host, self.mqtt_port, 60)
            self.mqtt_client.loop_start()
            
            # Wait for connection
            time.sleep(2)
            return self.mqtt_client.is_connected()
            
        except Exception as e:
            logger.error(f"MQTT connection failed: {e}")
            return False

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            logger.info("Connected to MQTT broker")
            # Publish online status
            client.publish(f"{self.device_name}/availability", "online", retain=True)
        else:
            logger.error(f"MQTT connection failed with code: {reason_code}")

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
        logger.warning(f"Disconnected from MQTT broker: {reason_code}")

    def send_discovery(self, stats: ModemStats):
        """Send Home Assistant MQTT autodiscovery messages."""
        if self.discovery_sent:
            return
        
        sensors = []
        
        # Basic sensors
        sensors.append({
            "name": "Internet Status",
            "unique_id": f"{self.device_name}_internet_status",
            "state_topic": f"{self.device_name}/state",
            "value_template": "{{ value_json.internet_status }}",
            "icon": "mdi:web"
        })
        
        sensors.append({
            "name": "System Uptime",
            "unique_id": f"{self.device_name}_uptime",
            "state_topic": f"{self.device_name}/state",
            "value_template": "{{ value_json.system_uptime }}",
            "icon": "mdi:clock-outline"
        })
        
        sensors.append({
            "name": "WAN IP",
            "unique_id": f"{self.device_name}_wan_ip",
            "state_topic": f"{self.device_name}/state",
            "value_template": "{{ value_json.wan_ip }}",
            "icon": "mdi:ip-network"
        })
        
        # Summary sensors
        sensors.extend([
            {
                "name": "DS SNR Min",
                "unique_id": f"{self.device_name}_ds_snr_min",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.ds_snr_min }}",
                "unit_of_measurement": "dB",
                "device_class": "signal_strength",
                "state_class": "measurement"
            },
            {
                "name": "DS SNR Max",
                "unique_id": f"{self.device_name}_ds_snr_max",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.ds_snr_max }}",
                "unit_of_measurement": "dB",
                "device_class": "signal_strength",
                "state_class": "measurement"
            },
            {
                "name": "DS SNR Avg",
                "unique_id": f"{self.device_name}_ds_snr_avg",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.ds_snr_avg }}",
                "unit_of_measurement": "dB",
                "device_class": "signal_strength",
                "state_class": "measurement"
            },
            {
                "name": "DS Power Min",
                "unique_id": f"{self.device_name}_ds_power_min",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.ds_power_min }}",
                "unit_of_measurement": "dBmV",
                "state_class": "measurement"
            },
            {
                "name": "DS Power Max",
                "unique_id": f"{self.device_name}_ds_power_max",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.ds_power_max }}",
                "unit_of_measurement": "dBmV",
                "state_class": "measurement"
            },
            {
                "name": "US Power Min",
                "unique_id": f"{self.device_name}_us_power_min",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.us_power_min }}",
                "unit_of_measurement": "dBmV",
                "state_class": "measurement"
            },
            {
                "name": "US Power Max",
                "unique_id": f"{self.device_name}_us_power_max",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.us_power_max }}",
                "unit_of_measurement": "dBmV",
                "state_class": "measurement"
            },
            {
                "name": "US Power Avg",
                "unique_id": f"{self.device_name}_us_power_avg",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.us_power_avg }}",
                "unit_of_measurement": "dBmV",
                "state_class": "measurement"
            },
            {
                "name": "Total Uncorrectable Codewords",
                "unique_id": f"{self.device_name}_uncorrectable",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.total_uncorrectable }}",
                "icon": "mdi:alert-circle",
                "state_class": "total_increasing"
            },
            {
                "name": "Total Correctable Codewords",
                "unique_id": f"{self.device_name}_correctable",
                "state_topic": f"{self.device_name}/state",
                "value_template": "{{ value_json.total_correctable }}",
                "icon": "mdi:check-circle",
                "state_class": "total_increasing"
            },
        ])
        
        # Per-channel sensors for first few downstream channels (to avoid sensor explosion)
        for ch in stats.downstream_channels[:4]:  # First 4 DS channels
            ch_id = ch.channel_id
            sensors.extend([
                {
                    "name": f"DS Ch{ch_id} SNR",
                    "unique_id": f"{self.device_name}_ds{ch_id}_snr",
                    "state_topic": f"{self.device_name}/channels",
                    "value_template": f"{{{{ value_json.ds_{ch_id}_snr }}}}",
                    "unit_of_measurement": "dB",
                    "device_class": "signal_strength",
                    "state_class": "measurement"
                },
                {
                    "name": f"DS Ch{ch_id} Power",
                    "unique_id": f"{self.device_name}_ds{ch_id}_power",
                    "state_topic": f"{self.device_name}/channels",
                    "value_template": f"{{{{ value_json.ds_{ch_id}_power }}}}",
                    "unit_of_measurement": "dBmV",
                    "state_class": "measurement"
                },
            ])
        
        # Per-channel sensors for upstream channels
        for ch in stats.upstream_channels:
            ch_id = ch.channel_id
            sensors.append({
                "name": f"US Ch{ch_id} Power",
                "unique_id": f"{self.device_name}_us{ch_id}_power",
                "state_topic": f"{self.device_name}/channels",
                "value_template": f"{{{{ value_json.us_{ch_id}_power }}}}",
                "unit_of_measurement": "dBmV",
                "state_class": "measurement"
            })
        
        # Publish discovery messages
        for sensor in sensors:
            sensor["device"] = self.device_info
            sensor["availability_topic"] = f"{self.device_name}/availability"
            
            discovery_topic = f"{self.mqtt_base_topic}/sensor/{self.device_name}/{sensor['unique_id']}/config"
            self.mqtt_client.publish(discovery_topic, json.dumps(sensor), retain=True)
        
        logger.info(f"Published {len(sensors)} sensor discovery messages")
        self.discovery_sent = True

    def publish_state(self, stats: ModemStats):
        """Publish current state to MQTT."""
        # Calculate summary values
        ds_snrs = [ch.snr_db for ch in stats.downstream_channels if ch.snr_db > 0]
        ds_powers = [ch.power_dbmv for ch in stats.downstream_channels]
        us_powers = [ch.power_dbmv for ch in stats.upstream_channels]
        
        state = {
            "internet_status": stats.internet_status,
            "system_uptime": stats.system_uptime,
            "wan_ip": stats.wan_ip,
            "timestamp": stats.timestamp,
            "ds_snr_min": min(ds_snrs) if ds_snrs else 0,
            "ds_snr_max": max(ds_snrs) if ds_snrs else 0,
            "ds_snr_avg": round(sum(ds_snrs) / len(ds_snrs), 1) if ds_snrs else 0,
            "ds_power_min": min(ds_powers) if ds_powers else 0,
            "ds_power_max": max(ds_powers) if ds_powers else 0,
            "us_power_min": min(us_powers) if us_powers else 0,
            "us_power_max": max(us_powers) if us_powers else 0,
            "us_power_avg": round(sum(us_powers) / len(us_powers), 1) if us_powers else 0,
            "total_uncorrectable": sum(cw.uncorrectable for cw in stats.error_codewords),
            "total_correctable": sum(cw.correctable for cw in stats.error_codewords),
        }
        
        self.mqtt_client.publish(f"{self.device_name}/state", json.dumps(state), retain=True)
        
        # Publish per-channel data
        channels = {}
        for ch in stats.downstream_channels:
            channels[f"ds_{ch.channel_id}_snr"] = ch.snr_db
            channels[f"ds_{ch.channel_id}_power"] = ch.power_dbmv
        for ch in stats.upstream_channels:
            channels[f"us_{ch.channel_id}_power"] = ch.power_dbmv
        
        self.mqtt_client.publish(f"{self.device_name}/channels", json.dumps(channels), retain=True)
        
        logger.info(f"Published modem stats - DS SNR: {state['ds_snr_min']}-{state['ds_snr_max']} dB")

    def run(self):
        """Main loop to poll modem and publish stats."""
        self.running = True
        
        # Set up signal handlers for clean shutdown
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        
        if not self.connect_mqtt():
            logger.error("Failed to connect to MQTT broker")
            return
        
        logger.info(f"Starting modem polling every {self.poll_interval} seconds")
        
        while self.running:
            try:
                stats = self.scraper.get_stats()
                
                if stats:
                    if not self.discovery_sent:
                        self.send_discovery(stats)
                    self.publish_state(stats)
                else:
                    logger.warning("Failed to get modem stats")
                
            except Exception as e:
                logger.error(f"Error in poll loop: {e}")
            
            # Sleep in small increments to allow clean shutdown
            for _ in range(self.poll_interval):
                if not self.running:
                    break
                time.sleep(1)
        
        # Clean shutdown
        if self.mqtt_client:
            self.mqtt_client.publish(f"{self.device_name}/availability", "offline", retain=True)
            self.mqtt_client.loop_stop()
            self.mqtt_client.disconnect()
        
        logger.info("Shutdown complete")

    def _signal_handler(self, signum, frame):
        logger.info("Received shutdown signal")
        self.running = False


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description='Helix Modem MQTT Publisher')
    
    # Modem settings
    parser.add_argument('--modem-host', default=os.getenv('MODEM_HOST', '10.0.0.1'),
                       help='Modem IP address')
    parser.add_argument('--modem-username', default=os.getenv('MODEM_USERNAME', 'admin'),
                       help='Modem login username')
    parser.add_argument('--modem-password', default=os.getenv('MODEM_PASSWORD', ''),
                       help='Modem login password')
    
    # MQTT settings
    parser.add_argument('--mqtt-host', default=os.getenv('MQTT_HOST', 'localhost'),
                       help='MQTT broker host')
    parser.add_argument('--mqtt-port', type=int, default=int(os.getenv('MQTT_PORT', '1883')),
                       help='MQTT broker port')
    parser.add_argument('--mqtt-username', default=os.getenv('MQTT_USERNAME'),
                       help='MQTT username')
    parser.add_argument('--mqtt-password', default=os.getenv('MQTT_PASSWORD'),
                       help='MQTT password')
    
    # Other settings
    parser.add_argument('--poll-interval', type=int, 
                       default=int(os.getenv('POLL_INTERVAL', '300')),
                       help='Polling interval in seconds (default: 300)')
    parser.add_argument('--device-name', default=os.getenv('DEVICE_NAME', 'helix_modem'),
                       help='Device name for MQTT topics')
    
    args = parser.parse_args()
    
    if not args.modem_password:
        parser.error("Modem password is required (--modem-password or MODEM_PASSWORD env)")
    
    publisher = HelixMQTTPublisher(
        modem_host=args.modem_host,
        modem_username=args.modem_username,
        modem_password=args.modem_password,
        mqtt_host=args.mqtt_host,
        mqtt_port=args.mqtt_port,
        mqtt_username=args.mqtt_username,
        mqtt_password=args.mqtt_password,
        poll_interval=args.poll_interval,
        device_name=args.device_name
    )
    
    publisher.run()


if __name__ == '__main__':
    main()