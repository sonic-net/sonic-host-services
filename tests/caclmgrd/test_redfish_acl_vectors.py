"""
    caclmgrd test redfish_acl vector

    Verifies that an ACL_TABLE with services=["REDFISH"] is translated into
    iptables rules targeting the REDFISH|config port (tcp/443 by default).
    Mirrors test_external_client_acl_vectors so the assertion shape is
    consistent across services.
"""
REDFISH_ACL_TEST_VECTOR = [
    [
        "Test single IPv4 src ip allow + default deny for REDFISH_ACL",
        {
            "config_db": {
                "ACL_TABLE": {
                    "REDFISH_ACL": {
                        "stage": "INGRESS",
                        "type": "CTRLPLANE",
                        "services": [
                            "REDFISH"
                        ]
                    }
                },
                "ACL_RULE": {
                    "REDFISH_ACL|ALLOW_MGMT": {
                        "PACKET_ACTION": "ACCEPT",
                        "PRIORITY": "9998",
                        "SRC_IP": "10.20.0.0/16"
                    },
                    "REDFISH_ACL|DENY_REST": {
                        "PACKET_ACTION": "DROP",
                        "PRIORITY": "1",
                        "SRC_IP": "0.0.0.0/0"
                    },
                },
                "DEVICE_METADATA": {
                    "localhost": {
                    }
                },
                "FEATURE": {"redfish": {"state": "enabled"}},
            },
            "return": [
                ['iptables', '-A', 'INPUT', '-p', 'tcp', '-s', '10.20.0.0/16', '--dport', '443', '-j', 'ACCEPT'],
                ['iptables', '-A', 'INPUT', '-p', 'tcp', '-s', '0.0.0.0/0', '--dport', '443', '-j', 'DROP'],
            ],
        }
    ],
    [
        "Test IPv6 src ip allow + default deny for REDFISH_ACL",
        {
            "config_db": {
                "ACL_TABLE": {
                    "REDFISH_ACL": {
                        "stage": "INGRESS",
                        "type": "CTRLPLANE",
                        "services": [
                            "REDFISH"
                        ]
                    }
                },
                "ACL_RULE": {
                    "REDFISH_ACL|ALLOW_MGMT_V6": {
                        "PACKET_ACTION": "ACCEPT",
                        "PRIORITY": "9998",
                        "SRC_IPV6": "2001:db8::/32"
                    },
                    "REDFISH_ACL|DENY_REST_V6": {
                        "PACKET_ACTION": "DROP",
                        "PRIORITY": "1",
                        "SRC_IPV6": "::/0"
                    },
                },
                "DEVICE_METADATA": {
                    "localhost": {
                    }
                },
                "FEATURE": {"redfish": {"state": "enabled"}},
            },
            "return": [
                ['ip6tables', '-A', 'INPUT', '-p', 'tcp', '-s', '2001:db8::/32', '--dport', '443', '-j', 'ACCEPT'],
                ['ip6tables', '-A', 'INPUT', '-p', 'tcp', '-s', '::/0', '--dport', '443', '-j', 'DROP'],
            ],
        }
    ],
]


# Same ACL_TABLE/ACL_RULE as the enabled vectors above, but with the redfish FEATURE
# state set to "disabled" (the non-BMC platform case, or an Aspeed box where the
# operator has disabled the feature). The gating test parametrizes over both IPv4
# and IPv6 to confirm the walker skips REDFISH service regardless of IP family.
REDFISH_ACL_DISABLED_FEATURE_VECTORS = [
    [
        "Disabled feature: IPv4 REDFISH ACL must be skipped",
        {
            "config_db": {
                "ACL_TABLE": {
                    "REDFISH_ACL": {
                        "stage": "INGRESS",
                        "type": "CTRLPLANE",
                        "services": [
                            "REDFISH"
                        ]
                    }
                },
                "ACL_RULE": {
                    "REDFISH_ACL|ALLOW_MGMT": {
                        "PACKET_ACTION": "ACCEPT",
                        "PRIORITY": "9998",
                        "SRC_IP": "10.20.0.0/16"
                    },
                    "REDFISH_ACL|DENY_REST": {
                        "PACKET_ACTION": "DROP",
                        "PRIORITY": "1",
                        "SRC_IP": "0.0.0.0/0"
                    },
                },
                "DEVICE_METADATA": {
                    "localhost": {
                    }
                },
                "FEATURE": {"redfish": {"state": "disabled"}},
            },
            "return": [],
        }
    ],
    [
        "Disabled feature: IPv6 REDFISH ACL must be skipped",
        {
            "config_db": {
                "ACL_TABLE": {
                    "REDFISH_ACL": {
                        "stage": "INGRESS",
                        "type": "CTRLPLANE",
                        "services": [
                            "REDFISH"
                        ]
                    }
                },
                "ACL_RULE": {
                    "REDFISH_ACL|ALLOW_MGMT_V6": {
                        "PACKET_ACTION": "ACCEPT",
                        "PRIORITY": "9998",
                        "SRC_IPV6": "2001:db8::/32"
                    },
                    "REDFISH_ACL|DENY_REST_V6": {
                        "PACKET_ACTION": "DROP",
                        "PRIORITY": "1",
                        "SRC_IPV6": "::/0"
                    },
                },
                "DEVICE_METADATA": {
                    "localhost": {
                    }
                },
                "FEATURE": {"redfish": {"state": "disabled"}},
            },
            "return": [],
        }
    ],
]


def _redfish_port_config_db(redfish_config, ipv6=False):
    sfx, src_allow, src_deny, key = ("_V6", "2001:db8::/32", "::/0", "SRC_IPV6") if ipv6 \
        else ("", "10.20.0.0/16", "0.0.0.0/0", "SRC_IP")
    config_db = {
        "ACL_TABLE": {
            "REDFISH_ACL": {
                "stage": "INGRESS",
                "type": "CTRLPLANE",
                "services": [
                    "REDFISH"
                ]
            }
        },
        "ACL_RULE": {
            "REDFISH_ACL|ALLOW_MGMT" + sfx: {
                "PACKET_ACTION": "ACCEPT",
                "PRIORITY": "9998",
                key: src_allow
            },
            "REDFISH_ACL|DENY_REST" + sfx: {
                "PACKET_ACTION": "DROP",
                "PRIORITY": "1",
                key: src_deny
            },
        },
        "DEVICE_METADATA": {
            "localhost": {
            }
        },
        "FEATURE": {"redfish": {"state": "enabled"}},
    }
    if redfish_config is not None:
        config_db["REDFISH"] = {"config": redfish_config}
    return config_db


def _redfish_port_rules(port, ipv6=False):
    if ipv6:
        return [
            ['ip6tables', '-A', 'INPUT', '-p', 'tcp', '-s', '2001:db8::/32', '--dport', port, '-j', 'ACCEPT'],
            ['ip6tables', '-A', 'INPUT', '-p', 'tcp', '-s', '::/0', '--dport', port, '-j', 'DROP'],
        ]
    return [
        ['iptables', '-A', 'INPUT', '-p', 'tcp', '-s', '10.20.0.0/16', '--dport', port, '-j', 'ACCEPT'],
        ['iptables', '-A', 'INPUT', '-p', 'tcp', '-s', '0.0.0.0/0', '--dport', port, '-j', 'DROP'],
    ]


# The REDFISH ACL follows the port bmcweb listens on, REDFISH|config port.
# An unset, non-numeric or out of range port falls back to 443, as bmcweb-start.sh does.
REDFISH_ACL_PORT_VECTORS = [
    [
        "IPv4 REDFISH ACL on configured port 8443",
        {"config_db": _redfish_port_config_db({"port": "8443"}), "port": "8443",
         "return": _redfish_port_rules("8443")},
    ],
    [
        "IPv6 REDFISH ACL on configured port 8443",
        {"config_db": _redfish_port_config_db({"port": "8443"}, ipv6=True), "port": "8443",
         "return": _redfish_port_rules("8443", ipv6=True)},
    ],
    [
        "REDFISH ACL on the highest port 65535",
        {"config_db": _redfish_port_config_db({"port": "65535"}), "port": "65535",
         "return": _redfish_port_rules("65535")},
    ],
    [
        "REDFISH ACL on port 1",
        {"config_db": _redfish_port_config_db({"port": "1"}), "port": "1",
         "return": _redfish_port_rules("1")},
    ],
    [
        "No REDFISH table: default port 443",
        {"config_db": _redfish_port_config_db(None), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "REDFISH|config without port: default port 443",
        {"config_db": _redfish_port_config_db({"NULL": "NULL"}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "Empty port: default port 443",
        {"config_db": _redfish_port_config_db({"port": ""}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "Non-numeric port: default port 443",
        {"config_db": _redfish_port_config_db({"port": "https"}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "Negative port: default port 443",
        {"config_db": _redfish_port_config_db({"port": "-1"}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "Port 0: default port 443",
        {"config_db": _redfish_port_config_db({"port": "0"}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "Port 65536: default port 443",
        {"config_db": _redfish_port_config_db({"port": "65536"}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "Non-ASCII digits: default port 443",
        {"config_db": _redfish_port_config_db({"port": "\u0668\u0664\u0664\u0663"}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "List-typed port: default port 443",
        {"config_db": _redfish_port_config_db({"port": ["8443"]}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "Port longer than int() accepts: default port 443",
        {"config_db": _redfish_port_config_db({"port": "9" * 5000}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
    [
        "Leading zeros are normalized: port 0000008443 is 8443",
        {"config_db": _redfish_port_config_db({"port": "0000008443"}), "port": "8443",
         "return": _redfish_port_rules("8443")},
    ],
    [
        "Leading zero is normalized: port 08443 is 8443",
        {"config_db": _redfish_port_config_db({"port": "08443"}), "port": "8443",
         "return": _redfish_port_rules("8443")},
    ],
    [
        "More leading zeros than int() accepts: still port 8443",
        {"config_db": _redfish_port_config_db({"port": "0" * 5000 + "8443"}), "port": "8443",
         "return": _redfish_port_rules("8443")},
    ],
    [
        "More zeros than int() accepts: default port 443",
        {"config_db": _redfish_port_config_db({"port": "0" * 5000}), "port": "443",
         "return": _redfish_port_rules("443")},
    ],
]
