#!/usr/bin/env python3
"""
Videotron Helix Modem Stats Scraper
Scrapes signal statistics from Technicolor CGM4331COM (XB7) modems
and publishes to Home Assistant via MQTT or REST API.

Tested with Videotron Helix firmware: Prod_23.2_231009
"""

import requests
import json
import time
import re
import logging
import os
from dataclasses import dataclass, asdict
from typing import Optional
from bs4 import BeautifulSoup

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@dataclass
class DownstreamChannel:
    channel_id: int
    lock_status: str
    frequency: str
    snr_db: float
    power_dbmv: float
    modulation: str


@dataclass
class UpstreamChannel:
    channel_id: int
    lock_status: str
    frequency: str
    symbol_rate: int
    power_dbmv: float
    modulation: str
    channel_type: str


@dataclass
class ErrorCodewords:
    channel_id: int
    unerrored: int
    correctable: int
    uncorrectable: int


@dataclass
class ModemStats:
    internet_status: str
    system_uptime: str
    wan_ip: str
    downstream_channels: list[DownstreamChannel]
    upstream_channels: list[UpstreamChannel]
    error_codewords: list[ErrorCodewords]
    timestamp: str


class HelixModemScraper:
    def __init__(
        self,
        host: str = "10.0.0.1",
        username: str = "admin",
        password: str = "",
        timeout: int = 30
    ):
        self.host = host
        self.base_url = f"http://{host}"
        self.username = username.lower()  # Modem lowercases username
        self.password = password
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        })

    def login(self) -> bool:
        """Authenticate to the modem and establish session."""
        try:
            login_url = f"{self.base_url}/check.jst"
            payload = {
                'username': self.username,
                'password': self.password,
                'locale': 'false'
            }
            
            response = self.session.post(
                login_url,
                data=payload,
                timeout=self.timeout,
                allow_redirects=False
            )
            
            # Successful login returns 302 redirect to at_a_glance.jst
            # and sets DUKSID cookie
            if response.status_code == 302:
                if 'DUKSID' in self.session.cookies.get_dict():
                    logger.info("Login successful")
                    return True
            
            # Check if we got redirected to login page (failed auth)
            if 'location' in response.headers:
                location = response.headers['location']
                if 'index' in location.lower() or 'login' in location.lower():
                    logger.error("Login failed - invalid credentials")
                    return False
            
            logger.error(f"Login failed - unexpected response: {response.status_code}")
            return False
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Login request failed: {e}")
            return False

    def fetch_stats_page(self) -> Optional[str]:
        """Fetch the network setup page containing signal stats."""
        try:
            stats_url = f"{self.base_url}/network_setup.jst"
            response = self.session.get(stats_url, timeout=self.timeout)
            
            if response.status_code == 200:
                # Check if we got redirected to login (session expired)
                if 'Gateway > Login' in response.text:
                    logger.warning("Session expired, need to re-login")
                    return None
                return response.text
            
            logger.error(f"Failed to fetch stats page: {response.status_code}")
            return None
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Stats page request failed: {e}")
            return None

    def parse_value(self, text: str) -> str:
        """Clean up extracted text values."""
        if text is None:
            return ""
        return text.strip()

    def parse_float(self, text: str) -> float:
        """Extract float value from text like '-5.8 dBmV' or '35.9 dB'."""
        if not text:
            return 0.0
        match = re.search(r'(-?\d+\.?\d*)', text)
        return float(match.group(1)) if match else 0.0

    def parse_int(self, text: str) -> int:
        """Extract integer value from text."""
        if not text:
            return 0
        match = re.search(r'(-?\d+)', text.replace(',', ''))
        return int(match.group(1)) if match else 0

    def parse_stats(self, html: str) -> Optional[ModemStats]:
        """Parse the HTML and extract all modem statistics."""
        try:
            # Use lxml parser - the modem's HTML has malformed tags (<th>...</td>)
            # that the default html.parser doesn't handle correctly
            soup = BeautifulSoup(html, 'lxml')
            
            # Extract basic info from form-row spans
            internet_status = ""
            system_uptime = ""
            wan_ip = ""
            
            for row in soup.find_all('div', class_='form-row'):
                label_span = row.find('span', class_='readonlyLabel')
                value_span = row.find('span', class_='value')
                
                if label_span and value_span:
                    label = self.parse_value(label_span.get_text())
                    value = self.parse_value(value_span.get_text())
                    
                    if 'Internet:' in label:
                        internet_status = value
                    elif 'System Uptime:' in label:
                        system_uptime = value
                    elif 'WAN IP Address (IPv4):' in label:
                        wan_ip = value

            # Find all data tables
            tables = soup.find_all('table', class_='data')
            
            downstream_channels = []
            upstream_channels = []
            error_codewords = []
            
            for table in tables:
                # Determine table type from header
                header = table.find('thead')
                if not header:
                    continue
                    
                header_text = header.get_text()
                tbody = table.find('tbody')
                if not tbody:
                    continue
                
                rows = tbody.find_all('tr')
                
                if 'Downstream' in header_text and 'Error' not in header_text:
                    downstream_channels = self._parse_downstream_table(rows)
                elif 'Upstream' in header_text:
                    upstream_channels = self._parse_upstream_table(rows)
                elif 'Error Codewords' in header_text:
                    error_codewords = self._parse_error_table(rows)
            
            return ModemStats(
                internet_status=internet_status,
                system_uptime=system_uptime,
                wan_ip=wan_ip,
                downstream_channels=downstream_channels,
                upstream_channels=upstream_channels,
                error_codewords=error_codewords,
                timestamp=time.strftime('%Y-%m-%d %H:%M:%S')
            )
            
        except Exception as e:
            logger.error(f"Failed to parse stats: {e}")
            return None

    def _parse_downstream_table(self, rows: list) -> list[DownstreamChannel]:
        """Parse downstream channel data from table rows."""
        channels = []
        data = {}
        
        for row in rows:
            cells = row.find_all(['th', 'td'])
            if len(cells) < 2:
                continue
                
            row_label = self.parse_value(cells[0].get_text())
            values = [self.parse_value(cell.get_text()) for cell in cells[1:]]
            data[row_label] = values
        
        # Build channel objects
        if 'Channel ID' in data:
            num_channels = len(data['Channel ID'])
            for i in range(num_channels):
                try:
                    channel = DownstreamChannel(
                        channel_id=self.parse_int(data.get('Channel ID', [''])[i]),
                        lock_status=data.get('Lock Status', [''])[i] if i < len(data.get('Lock Status', [])) else '',
                        frequency=data.get('Frequency', [''])[i] if i < len(data.get('Frequency', [])) else '',
                        snr_db=self.parse_float(data.get('SNR', [''])[i]) if i < len(data.get('SNR', [])) else 0.0,
                        power_dbmv=self.parse_float(data.get('Power Level', [''])[i]) if i < len(data.get('Power Level', [])) else 0.0,
                        modulation=data.get('Modulation', [''])[i] if i < len(data.get('Modulation', [])) else ''
                    )
                    channels.append(channel)
                except (IndexError, ValueError) as e:
                    logger.warning(f"Error parsing downstream channel {i}: {e}")
        
        return channels

    def _parse_upstream_table(self, rows: list) -> list[UpstreamChannel]:
        """Parse upstream channel data from table rows."""
        channels = []
        data = {}
        
        for row in rows:
            cells = row.find_all(['th', 'td'])
            if len(cells) < 2:
                continue
                
            row_label = self.parse_value(cells[0].get_text())
            values = [self.parse_value(cell.get_text()) for cell in cells[1:]]
            data[row_label] = values
        
        if 'Channel ID' in data:
            num_channels = len(data['Channel ID'])
            for i in range(num_channels):
                try:
                    channel = UpstreamChannel(
                        channel_id=self.parse_int(data.get('Channel ID', [''])[i]),
                        lock_status=data.get('Lock Status', [''])[i] if i < len(data.get('Lock Status', [])) else '',
                        frequency=data.get('Frequency', [''])[i] if i < len(data.get('Frequency', [])) else '',
                        symbol_rate=self.parse_int(data.get('Symbol Rate', [''])[i]) if i < len(data.get('Symbol Rate', [])) else 0,
                        power_dbmv=self.parse_float(data.get('Power Level', [''])[i]) if i < len(data.get('Power Level', [])) else 0.0,
                        modulation=data.get('Modulation', [''])[i] if i < len(data.get('Modulation', [])) else '',
                        channel_type=data.get('Channel Type', [''])[i] if i < len(data.get('Channel Type', [])) else ''
                    )
                    channels.append(channel)
                except (IndexError, ValueError) as e:
                    logger.warning(f"Error parsing upstream channel {i}: {e}")
        
        return channels

    def _parse_error_table(self, rows: list) -> list[ErrorCodewords]:
        """Parse error codewords data from table rows."""
        codewords = []
        data = {}
        
        for row in rows:
            cells = row.find_all(['th', 'td'])
            if len(cells) < 2:
                continue
                
            row_label = self.parse_value(cells[0].get_text())
            values = [self.parse_value(cell.get_text()) for cell in cells[1:]]
            data[row_label] = values
        
        if 'Channel ID' in data:
            num_channels = len(data['Channel ID'])
            for i in range(num_channels):
                try:
                    cw = ErrorCodewords(
                        channel_id=self.parse_int(data.get('Channel ID', [''])[i]),
                        unerrored=self.parse_int(data.get('Unerrored Codewords', [''])[i]) if i < len(data.get('Unerrored Codewords', [])) else 0,
                        correctable=self.parse_int(data.get('Correctable Codewords', [''])[i]) if i < len(data.get('Correctable Codewords', [])) else 0,
                        uncorrectable=self.parse_int(data.get('Uncorrectable Codewords', [''])[i]) if i < len(data.get('Uncorrectable Codewords', [])) else 0
                    )
                    codewords.append(cw)
                except (IndexError, ValueError) as e:
                    logger.warning(f"Error parsing error codewords {i}: {e}")
        
        return codewords

    def get_stats(self) -> Optional[ModemStats]:
        """Main method to login and fetch stats."""
        if not self.login():
            return None
        
        html = self.fetch_stats_page()
        if not html:
            return None
        
        return self.parse_stats(html)

    def to_dict(self, stats: ModemStats) -> dict:
        """Convert ModemStats to a dictionary for JSON serialization."""
        return {
            'internet_status': stats.internet_status,
            'system_uptime': stats.system_uptime,
            'wan_ip': stats.wan_ip,
            'timestamp': stats.timestamp,
            'downstream_channels': [asdict(ch) for ch in stats.downstream_channels],
            'upstream_channels': [asdict(ch) for ch in stats.upstream_channels],
            'error_codewords': [asdict(cw) for cw in stats.error_codewords]
        }

    def to_ha_sensors(self, stats: ModemStats) -> dict:
        """Convert stats to Home Assistant sensor format."""
        sensors = {
            'helix_modem_internet_status': stats.internet_status,
            'helix_modem_uptime': stats.system_uptime,
            'helix_modem_wan_ip': stats.wan_ip,
        }
        
        # Add downstream channel sensors
        for ch in stats.downstream_channels:
            prefix = f'helix_ds_ch{ch.channel_id}'
            sensors[f'{prefix}_snr'] = ch.snr_db
            sensors[f'{prefix}_power'] = ch.power_dbmv
            sensors[f'{prefix}_frequency'] = ch.frequency
            sensors[f'{prefix}_lock_status'] = ch.lock_status
            sensors[f'{prefix}_modulation'] = ch.modulation
        
        # Add upstream channel sensors
        for ch in stats.upstream_channels:
            prefix = f'helix_us_ch{ch.channel_id}'
            sensors[f'{prefix}_power'] = ch.power_dbmv
            sensors[f'{prefix}_frequency'] = ch.frequency
            sensors[f'{prefix}_lock_status'] = ch.lock_status
            sensors[f'{prefix}_symbol_rate'] = ch.symbol_rate
        
        # Add summary stats
        if stats.downstream_channels:
            ds_snrs = [ch.snr_db for ch in stats.downstream_channels if ch.snr_db > 0]
            ds_powers = [ch.power_dbmv for ch in stats.downstream_channels]
            if ds_snrs:
                sensors['helix_ds_snr_min'] = min(ds_snrs)
                sensors['helix_ds_snr_max'] = max(ds_snrs)
                sensors['helix_ds_snr_avg'] = round(sum(ds_snrs) / len(ds_snrs), 1)
            if ds_powers:
                sensors['helix_ds_power_min'] = min(ds_powers)
                sensors['helix_ds_power_max'] = max(ds_powers)
        
        if stats.upstream_channels:
            us_powers = [ch.power_dbmv for ch in stats.upstream_channels]
            if us_powers:
                sensors['helix_us_power_min'] = min(us_powers)
                sensors['helix_us_power_max'] = max(us_powers)
                sensors['helix_us_power_avg'] = round(sum(us_powers) / len(us_powers), 1)
        
        # Add total error counts
        if stats.error_codewords:
            total_uncorrectable = sum(cw.uncorrectable for cw in stats.error_codewords)
            total_correctable = sum(cw.correctable for cw in stats.error_codewords)
            sensors['helix_total_uncorrectable_codewords'] = total_uncorrectable
            sensors['helix_total_correctable_codewords'] = total_correctable
        
        return sensors


def main():
    """Main entry point for testing."""
    import argparse
    
    parser = argparse.ArgumentParser(description='Videotron Helix Modem Stats Scraper')
    parser.add_argument('--host', default='10.0.0.1', help='Modem IP address')
    parser.add_argument('--username', default='admin', help='Login username')
    parser.add_argument('--password', required=True, help='Login password')
    parser.add_argument('--format', choices=['json', 'ha'], default='json',
                       help='Output format: json (full) or ha (Home Assistant sensors)')
    parser.add_argument('--pretty', action='store_true', help='Pretty print JSON output')
    
    args = parser.parse_args()
    
    scraper = HelixModemScraper(
        host=args.host,
        username=args.username,
        password=args.password
    )
    
    stats = scraper.get_stats()
    
    if stats:
        if args.format == 'ha':
            output = scraper.to_ha_sensors(stats)
        else:
            output = scraper.to_dict(stats)
        
        indent = 2 if args.pretty else None
        print(json.dumps(output, indent=indent))
        return 0
    else:
        logger.error("Failed to retrieve modem stats")
        return 1


if __name__ == '__main__':
    exit(main())
