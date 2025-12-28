
#!/usr/bin/env python3
import argparse
import sys
import os
import subprocess
import re
from datetime import datetime

# --- Configuration ---
LOG_FILE = "/var/log/interface_monitor.log"

def log_to_file(status, message, details):
    """Appends the result to a local log file with a timestamp."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_entry = "[{}] {}: {} Details: {}\n".format(timestamp, status, message, details)
    try:
        with open(LOG_FILE, "a") as f:
            f.write(log_entry)
    except IOError:
        pass

def exit_nagios(status, message, info_list, perf_data=""):
    """Exits with Nagios codes and logs locally."""
    codes = {"OK": 0, "WARNING": 1, "CRITICAL": 2, "UNKNOWN": 3}
    details = " | ".join(info_list)
    full_output = "{}: {} [{}] | {}".format(status, message, details, perf_data)
    
    log_to_file(status, message, details)
    
    print(full_output)
    sys.exit(codes.get(status, 3))

def get_subprocess_args():
    """Returns compatible arguments for subprocess based on Python version."""
    # text=True was added in Python 3.7. For 3.6, we use universal_newlines.
    if sys.version_info >= (3, 7):
        return {"text": True}
    return {"universal_newlines": True}

def check_bonding(interface, warn, crit):
    bond_file = "/proc/net/bonding/{}".format(interface)
    if not os.path.exists(bond_file):
        exit_nagios("CRITICAL", "Bonding file not found: {}".format(bond_file), [], "")

    with open(bond_file, 'r') as f:
        content = f.read()

    slaves_info = []
    down_slaves = []
    max_failures = 0
    current_slave = None
    current_status = "unknown"

    for line in content.splitlines():
        line = line.strip()
        if line.startswith("Slave Interface:"):
            current_slave = line.split(":")[1].strip()
        elif line.startswith("MII Status:") and current_slave:
            current_status = line.split(":")[1].strip()
            if current_status.lower() == "down":
                down_slaves.append(current_slave)
        elif line.startswith("Link Failure Count:"):
            count = int(line.split(":")[1].strip())
            slaves_info.append("{}:{}(fail={})".format(current_slave, current_status.upper(), count))
            if count > max_failures:
                max_failures = count

    perf_data = "max_link_failures={};{};{};0".format(max_failures, warn, crit)
    
    if down_slaves:
        return "CRITICAL", "Slave(s) DOWN: {}".format(', '.join(down_slaves)), slaves_info, perf_data
    if max_failures >= crit:
        return "CRITICAL", "High failure count ({})".format(max_failures), slaves_info, perf_data
    if max_failures >= warn:
        return "WARNING", "Elevated failure count ({})".format(max_failures), slaves_info, perf_data
    
    return "OK", "Interface {} healthy".format(interface), slaves_info, perf_data

def check_teaming(interface, warn, crit):
    if subprocess.call(["which", "teamdctl"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0:
        exit_nagios("CRITICAL", "'teamdctl' missing", [], "")

    sub_args = get_subprocess_args()
    try:
        # Use **sub_args to unpack either text=True or universal_newlines=True
        output = subprocess.check_output(["teamdctl", interface, "state"], 
                                          stderr=subprocess.STDOUT, 
                                          **sub_args)
    except subprocess.CalledProcessError as e:
        exit_nagios("CRITICAL", "teamdctl error: {}".format(e.output.strip()), [], "")

    ports_info = []
    down_ports = []
    max_failures = 0
    current_port = None
    
    for line in output.splitlines():
        port_match = re.search(r'^\s+(port\d+|[a-zA-Z0-9.\-_]+):', line)
        if port_match:
            current_port = port_match.group(1)
            continue
        
        if current_port:
            if "link: down" in line:
                down_ports.append(current_port)
            
            if "link_watch_events:" in line:
                count = int(re.sub(r'[^\d]', '', line.split(":")[1]))
                status = "DOWN" if current_port in down_ports else "UP"
                ports_info.append("{}:{}(events={})".format(current_port, status, count))
                if count > max_failures:
                    max_failures = count

    perf_data = "max_link_events={};{};{};0".format(max_failures, warn, crit)

    if down_ports:
        return "CRITICAL", "Port(s) DOWN: {}".format(', '.join(down_ports)), ports_info, perf_data
    if max_failures >= crit:
        return "CRITICAL", "High event count ({})".format(max_failures), ports_info, perf_data
    if max_failures >= warn:
        return "WARNING", "Elevated event count ({})".format(max_failures), ports_info, perf_data

    return "OK", "Interface {} healthy".format(interface), ports_info, perf_data

def main():
    parser = argparse.ArgumentParser(description="Monitor Linux Bonding/Teaming with Local Logging.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("-b", "--bond", help="Bonding interface (e.g., bond0)")
    group.add_argument("-t", "--team", help="Teaming interface (e.g., team0)")
    parser.add_argument("-w", "--warning", type=int, default=1, help="Warning threshold")
    parser.add_argument("-c", "--critical", type=int, default=5, help="Critical threshold")

    args = parser.parse_args()

    if args.bond:
        status, msg, info, perf = check_bonding(args.bond, args.warning, args.critical)
    else:
        status, msg, info, perf = check_teaming(args.team, args.warning, args.critical)

    exit_nagios(status, msg, info, perf)

if __name__ == "__main__":
    main()