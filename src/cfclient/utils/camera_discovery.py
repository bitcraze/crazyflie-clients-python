#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
#     ||          ____  _ __
#  +------+      / __ )(_) /_______________ _____  ___
#  | 0xBC |     / __  / / __/ ___/ ___/ __ `/_  / / _ \
#  +------+    / /_/ / / /_/ /__/ /  / /_/ / / /_/  __/
#   ||  ||    /_____/_/\__/\___/_/   \__,_/ /___/\___/
#
#  Copyright (C) 2011-2026 Bitcraze AB
#
#  Crazyflie Nano Quadcopter Client
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.

#  You should have received a copy of the GNU General Public License along with
#  this program; if not, write to the Free Software Foundation, Inc.,
#  51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.


"""
Finding the camera deck on the network.

The deck answers mDNS as bccam-XXXXXX.local and announces the service _bccam._udp, with the port of its stream. This is
the only place that knows how it is found, so that it can be replaced with an address from the API of the deck later.
"""

import ipaddress
import logging
import socket
import time
from collections import namedtuple

__author__ = 'Bitcraze AB'
__all__ = ['CameraAddress', 'discover', 'resolve']

logger = logging.getLogger(__name__)

SERVICE_TYPE = '_bccam._udp.local.'

CameraAddress = namedtuple('CameraAddress', 'name host port')


def discover(timeout=2.0):
    """The camera decks found on the network, a list of CameraAddress. Empty if none, or if the zeroconf package
    that does the looking is not there."""
    try:
        from zeroconf import ServiceBrowser, Zeroconf
    except ImportError:
        logger.warning('The zeroconf package is not installed, cannot look for camera decks')
        return []

    names = []

    class Listener:
        def add_service(self, zc, type_, name):
            names.append(name)

        def update_service(self, zc, type_, name):
            pass

        def remove_service(self, zc, type_, name):
            pass

    found = []
    zc = Zeroconf()
    try:
        browser = ServiceBrowser(zc, SERVICE_TYPE, Listener())
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(0.1)
            if names and time.time() > deadline - timeout / 2:
                break
        browser.cancel()
        for name in names:
            info = zc.get_service_info(SERVICE_TYPE, name, timeout=1500)
            if info is None:
                continue
            for address in info.parsed_addresses():
                if ':' not in address:        # IPv4 only
                    found.append(CameraAddress(name.split('.')[0], address, info.port))
                    break
    except Exception:
        logger.exception('Looking for camera decks failed')
    finally:
        zc.close()
    return sorted(found)


def resolve(host):
    """The IPv4 address of a host name or address typed by the user, None if it can not be found"""
    host = host.strip()
    try:
        ipaddress.IPv4Address(host)
        return host
    except ValueError:
        pass
    try:
        return socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
    except OSError:
        return None
