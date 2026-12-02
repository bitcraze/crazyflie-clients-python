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
The ways a WiFi camera deck can be connected.
"""

from enum import Enum

__author__ = 'Bitcraze AB'
__all__ = ['AddressMode', 'WifiMode']


class WifiMode(Enum):
    # The deck joins an existing network (station), this computer joins the same network
    JOIN = 1
    # The deck creates its own network (access point), this computer joins the deck's network
    CREATE = 2
    # The deck does both at once, not tested on the deck yet
    BOTH = 3


class AddressMode(Enum):
    """How the camera deck gets its address on the network, the network settings next to the Wifi mode"""
    # The deck hands out addresses to the devices on its own network (DHCP server), which an access point needs
    SHARED = 1
    # The deck asks the network for an address (DHCP client)
    AUTO = 2
    # The deck is told its address, netmask and gateway
    MANUAL = 3
