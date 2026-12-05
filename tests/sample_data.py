"""Representative vManage payloads, trimmed to the fields the tools read."""

DEVICES = [
    {
        "host-name": "BR1-EDGE1",
        "system-ip": "10.0.0.11",
        "site-id": "1001",
        "device-type": "vedge",
        "device-model": "vedge-C8000V",
        "reachability": "reachable",
        "status": "normal",
        "version": "20.9.1",
        "personality": "vedge",
        "uuid": "C8K-AAAA-0001",
        "chasisNumber": "C8K-AAAA-0001",
    },
    {
        "host-name": "BR2-EDGE1",
        "system-ip": "10.0.0.12",
        "site-id": "1002",
        "device-type": "vedge",
        "device-model": "vedge-C8000V",
        "reachability": "unreachable",
        "status": "normal",
        "version": "20.9.1",
        "personality": "vedge",
        "uuid": "C8K-AAAA-0002",
    },
    {
        "host-name": "VSMART1",
        "system-ip": "10.0.0.2",
        "site-id": "1",
        "device-type": "vsmart",
        "device-model": "vsmart",
        "reachability": "reachable",
        "status": "normal",
        "version": "20.9.2",
        "personality": "vsmart",
    },
]

CONTROL_CONNECTIONS = [
    {
        "system-ip": "10.0.0.11",
        "peer-type": "vsmart",
        "peer-system-ip": "10.0.0.2",
        "state": "up",
        "local-color": "mpls",
        "site-id": "1",
        "protocol": "dtls",
    },
    {
        "system-ip": "10.0.0.11",
        "peer-type": "vmanage",
        "peer-system-ip": "10.0.0.1",
        "state": "connect",
        "local-color": "mpls",
        "site-id": "1",
        "protocol": "dtls",
    },
]

BFD_SESSIONS = [
    {
        "system-ip": "10.0.0.11",
        "state": "up",
        "local-color": "mpls",
        "color": "mpls",
        "src-ip": "192.0.2.11",
        "dst-ip": "192.0.2.12",
        "site-id": "1002",
        "uptime": "0:01:22:33",
    },
    {
        "system-ip": "10.0.0.11",
        "state": "down",
        "local-color": "biz-internet",
        "color": "biz-internet",
        "src-ip": "198.51.100.11",
        "dst-ip": "198.51.100.12",
        "site-id": "1002",
    },
]

SYSTEM_STATUS = [
    {
        "vdevice-host-name": "BR1-EDGE1",
        "vdevice-name": "10.0.0.11",
        "state": "green",
        "uptime": "10 days",
        "mem_used": 2048,
        "mem_total": 8192,
        "cpu_idle": 91.5,
        "version": "20.9.1",
        "reboot_reason": "Initiated by user",
    }
]

APPROUTE_STATS = [
    {
        "name": "10.0.0.11:mpls-10.0.0.12:mpls",
        "local_system_ip": "10.0.0.11",
        "remote_system_ip": "10.0.0.12",
        "local_color": "mpls",
        "remote_color": "mpls",
        "latency": 22.0,
        "loss_percentage": 0.1,
        "jitter": 3.0,
        "vqoe_score": 9.8,
    },
    {
        "name": "10.0.0.11:biz-internet-10.0.0.12:biz-internet",
        "local_system_ip": "10.0.0.11",
        "remote_system_ip": "10.0.0.12",
        "local_color": "biz-internet",
        "remote_color": "biz-internet",
        "latency": 310.0,
        "loss_percentage": 7.5,
        "jitter": 45.0,
        "vqoe_score": 3.1,
    },
]

ALARMS = [
    {
        "severity": "critical",
        "component": "BFD",
        "rule_name_display": "BFD_Session_Down",
        "host_name": "BR2-EDGE1",
        "system_ip": "10.0.0.12",
        "active": True,
        "message": "BFD session down",
        "entry_time": 1700000000000,
    },
    {
        "severity": "major",
        "component": "Control",
        "rule_name_display": "Control_Connection_Down",
        "host_name": "BR2-EDGE1",
        "system_ip": "10.0.0.12",
        "active": False,
        "message": "Control connection down",
        "entry_time": 1700000100000,
    },
]

DEVICE_TEMPLATES = [
    {
        "templateId": "tmpl-001",
        "templateName": "Branch-C8000V",
        "templateDescription": "Standard branch template",
        "deviceType": "vedge-C8000V",
        "devicesAttached": 2,
        "configType": "template",
        "factoryDefault": False,
    },
    {
        "templateId": "tmpl-002",
        "templateName": "Unused-Template",
        "deviceType": "vedge-C8000V",
        "devicesAttached": 0,
        "configType": "template",
        "factoryDefault": False,
    },
]

VSMART_POLICIES = [
    {
        "policyId": "pol-001",
        "policyName": "Prod-Central-Policy",
        "policyDescription": "App-route + data policy",
        "isPolicyActivated": True,
        "policyVersion": "3",
    },
    {
        "policyId": "pol-002",
        "policyName": "Maintenance-Policy",
        "isPolicyActivated": False,
        "policyVersion": "1",
    },
]

CONFIG_GROUPS = [
    {
        "name": "CG_SITE_1",
        "id": "cg-0001",
        "description": "Site 1 branch group",
        "solution": "sdwan",
        "numberOfDevices": 1,
        "numberOfDevicesUpToDate": 0,
        "version": 4,
        "profiles": [
            {"type": "system", "name": "SYS_PROF_1", "id": "prof-sys-1"},
            {"type": "cli", "name": "CLI_Addon_1", "id": "prof-cli-1"},
            {"type": "transport", "name": "TRANSP_PROF_1", "id": "prof-tr-1"},
        ],
    },
    {
        "name": "CG_SITE_2",
        "id": "cg-0002",
        "solution": "sdwan",
        "numberOfDevices": 0,
        "numberOfDevicesUpToDate": 0,
        "profiles": [],
    },
]

CG_ASSOCIATED = {
    "devices": [
        {
            "id": "C8K-AAAA-0001",
            "host-name": "BR1-EDGE1",
            "site-id": "1001",
            "deviceModel": "vedge-C8000V",
            "deviceIP": "10.0.0.11",
            "device-lock": "Yes",
            "configStatusMessage": "In Sync",
            "configGroupUpToDate": "False",
            "isDeployable": True,
            "tags": ["EdgeDevice_01"],
        }
    ]
}

CG_VARIABLES = {
    "family": "sdwan",
    "devices": [
        {
            "device-id": "C8K-AAAA-0001",
            "variables": [
                {"name": "system_ip", "value": "10.0.0.11"},
                {"name": "host_name", "value": "BR1-EDGE1"},
            ],
        }
    ],
}

CLI_PROFILES = [
    {"profileId": "prof-cli-1", "profileName": "CLI_Addon_1",
     "profileType": "cli", "solution": "sdwan"},
]

SYSTEM_PROFILES = [
    {"profileId": "prof-sys-1", "profileName": "SYS_PROF_1",
     "profileType": "system", "solution": "sdwan"},
]

SYSTEM_PROFILE_DETAILS = {
    "profileId": "prof-sys-1",
    "profileName": "SYS_PROF_1",
    "profileType": "system",
    "solution": "sdwan",
    "profileParcelCount": 1,
    "associatedProfileParcels": [
        {
            "parcelType": "global",
            "parcelId": "parcel-global-1",
            "payload": {"name": "GLOBAL_1"},
        }
    ],
}

CLI_PROFILE_DETAILS = {
    "profileId": "prof-cli-1",
    "profileName": "CLI_Addon_1",
    "profileType": "cli",
    "profileParcelCount": 1,
    "associatedProfileParcels": [
        {
            "parcelType": "config",
            "parcelId": "parcel-cli-1",
            "payload": {"name": "Add_on_CLI"},
        }
    ],
}

GLOBAL_PARCEL = {
    "parcelId": "parcel-global-1",
    "parcelType": "global",
    "payload": {
        "name": "GLOBAL_1",
        "description": "globals",
        "data": {
            "services_global": {
                "services_ip": {
                    "servicesGlobalServicesIpCdp": {
                        "optionType": "default", "value": True,
                    },
                }
            }
        },
    },
}

CLI_PARCEL = {
    "parcelId": "parcel-cli-1",
    "parcelType": "config",
    "payload": {
        "name": "Add_on_CLI",
        "description": " ",
        "data": {"config": "ip name-server 192.0.2.53"},
    },
}

#: WAN-edge inventory as a config-group fabric reports it: membership shows
#: up as "managed-by", not as a configGroupName field.
CG_VEDGES = [
    {
        "host-name": "BR1-EDGE1",
        "uuid": "C8K-AAAA-0001",
        "chasisNumber": "C8K-AAAA-0001",
        "deviceIP": "10.0.0.11",
        "site-id": "1001",
        "deviceModel": "vedge-C8000V",
        "managed-by": "Config-Group CG_SITE_1",
        "configOperationMode": "vmanage",
        "device-lock": "Yes",
        "configStatusMessage": "In Sync",
    },
    {
        "host-name": "BR2-EDGE1",
        "uuid": "C8K-AAAA-0002",
        "deviceIP": "10.0.0.12",
        "site-id": "1002",
        "deviceModel": "vedge-C8000V",
        "managed-by": "CLI",
    },
]

#: Routes covering the config-group and feature-profile tool surface.
CONFIG_GROUP_ROUTES = {
    "/dataservice/device": {"data": DEVICES},
    "/dataservice/system/device/vedges": {"data": CG_VEDGES},
    "/dataservice/v1/config-group": {"data": CONFIG_GROUPS},
    "/dataservice/v1/config-group/cg-0001/device/associate": CG_ASSOCIATED,
    "/dataservice/v1/config-group/cg-0001/device/variables": CG_VARIABLES,
    "/dataservice/v1/config-group/cg-0002/device/associate": {"devices": []},
    "/dataservice/v1/feature-profile/sdwan/system": {"data": SYSTEM_PROFILES},
    "/dataservice/v1/feature-profile/sdwan/transport": {"data": []},
    "/dataservice/v1/feature-profile/sdwan/service": {"data": []},
    "/dataservice/v1/feature-profile/sdwan/cli": {"data": CLI_PROFILES},
    "/dataservice/v1/feature-profile/sdwan/policy-object": {"data": []},
    "/dataservice/v1/feature-profile/sdwan/system/prof-sys-1": SYSTEM_PROFILE_DETAILS,
    "/dataservice/v1/feature-profile/sdwan/cli/prof-cli-1": CLI_PROFILE_DETAILS,
    "/dataservice/v1/feature-profile/sdwan/system/prof-sys-1/global/parcel-global-1":
        GLOBAL_PARCEL,
    "/dataservice/v1/feature-profile/sdwan/cli/prof-cli-1/config/parcel-cli-1":
        CLI_PARCEL,
    "/dataservice/template/config/running/C8K-AAAA-0001": {
        "config": "system\n host-name BR1-EDGE1\n!"
    },
}

#: Routes covering the read-only tool surface.
READ_ROUTES = {
    "/dataservice/device": {"data": DEVICES},
    "/dataservice/device/control/connections": {"data": CONTROL_CONNECTIONS},
    "/dataservice/device/bfd/sessions": {"data": BFD_SESSIONS},
    "/dataservice/device/system/status": {"data": SYSTEM_STATUS},
    "/dataservice/device/omp/peers": {"data": []},
    "/dataservice/device/interface": {"data": []},
    "/dataservice/statistics/approute": {"data": APPROUTE_STATS},
    "/dataservice/statistics/interface": {"data": []},
    "/dataservice/alarms": {"data": ALARMS},
    "/dataservice/event": {"data": []},
    "/dataservice/event/page": {"data": [], "pageInfo": {"totalCount": 0}},
    "/dataservice/template/device": {"data": DEVICE_TEMPLATES},
    "/dataservice/template/feature": {"data": []},
    "/dataservice/template/policy/vsmart": {"data": VSMART_POLICIES},
    "/dataservice/template/policy/vedge": {"data": []},
    "/dataservice/system/device/vedges": {"data": DEVICES[:2]},
    "/dataservice/system/device/controllers": {"data": DEVICES[2:]},
}
