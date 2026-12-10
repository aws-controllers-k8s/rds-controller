# Copyright Amazon.com Inc. or its affiliates. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License"). You may
# not use this file except in compliance with the License. A copy of the
# License is located at
#
#	 http://aws.amazon.com/apache2.0/
#
# or in the "license" file accompanying this file. This file is distributed
# on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either
# express or implied. See the License for the specific language governing
# permissions and limitations under the License.

"""Integration tests for DBInstance storage type changes
"""

import pytest

from acktest.k8s import condition as ack_condition
from acktest.k8s import resource as k8s
from acktest.resources import random_suffix_name
from e2e import service_marker, CRD_GROUP, CRD_VERSION, load_rds_resource
from e2e.replacement_values import REPLACEMENT_VALUES
from e2e import db_instance

RESOURCE_PLURAL = 'dbinstances'

MAX_WAIT_FOR_SYNCED_MINUTES = 20

# A storage type change goes through modifying and storage-optimization before
# the instance is available again, which can take well over 20 minutes.
MAX_WAIT_FOR_STORAGE_CHANGE_SECONDS = 60*45
MAX_WAIT_FOR_SYNCED_AFTER_STORAGE_CHANGE_MINUTES = 45


def available_with_storage_type(storage_type: str):
    def match(record: dict) -> bool:
        return (record is not None
                and record.get('DBInstanceStatus') == 'available'
                and record.get('StorageType') == storage_type)
    return match


@pytest.fixture
def postgres17_gp3_instance():
    db_instance_id = random_suffix_name("pg17-gp3", 20)

    replacements = REPLACEMENT_VALUES.copy()
    replacements["DB_INSTANCE_ID"] = db_instance_id

    resource_data = load_rds_resource(
        "db_instance_postgres17_gp3",
        additional_replacements=replacements,
    )

    ref = k8s.CustomResourceReference(
        CRD_GROUP, CRD_VERSION, RESOURCE_PLURAL,
        db_instance_id, namespace="default",
    )
    k8s.create_custom_resource(ref, resource_data)
    cr = k8s.wait_resource_consumed_by_controller(ref)

    assert cr is not None
    assert k8s.get_resource_exists(ref)

    yield (ref, cr)

    try:
        _, deleted = k8s.delete_custom_resource(ref, 3, 10)
    except:
        pass
    db_instance.wait_until_deleted(db_instance_id)


@service_marker
class TestDBInstanceStorageType:
    def test_gp3_to_io2_with_zero_storage_throughput(
            self,
            postgres17_gp3_instance,
    ):
        (ref, cr) = postgres17_gp3_instance
        db_instance_id = cr["spec"]["dbInstanceIdentifier"]

        assert k8s.wait_on_condition(
            ref, "ACK.ResourceSynced", "True",
            wait_periods=MAX_WAIT_FOR_SYNCED_MINUTES,
        )

        # The manifest leaves storageThroughput unset, so the controller
        # late-initializes it with the gp3 baseline that RDS reports.
        cr = k8s.get_resource(ref)
        assert cr["spec"].get("storageThroughput") is not None

        synced_before = ack_condition.get_synced_last_transition_time(ref)

        # io2 doesn't support storage throughput. Setting it to 0 in the same
        # change replaces the late-initialized gp3 value.
        k8s.patch_custom_resource(ref, {
            "spec": {
                "storageType": "io2",
                "iops": 1000,
                "allocatedStorage": 100,
                "storageThroughput": 0,
            },
        })

        db_instance.wait_until(
            db_instance_id,
            available_with_storage_type("io2"),
            timeout_seconds=MAX_WAIT_FOR_STORAGE_CHANGE_SECONDS,
        )

        # Once RDS stops reporting storage throughput, the 0 in the spec must
        # not produce another ModifyDBInstance, which RDS would reject.
        assert k8s.wait_on_condition_after(
            ref, "ACK.ResourceSynced", "True",
            last_transition_after=synced_before,
            wait_periods=MAX_WAIT_FOR_SYNCED_AFTER_STORAGE_CHANGE_MINUTES,
        )
        terminal = k8s.get_resource_condition(ref, "ACK.Terminal")
        assert terminal is None or terminal["status"] != "True"

        cr = k8s.get_resource(ref)
        assert cr["spec"]["storageThroughput"] == 0

        latest = db_instance.get(db_instance_id)
        assert latest is not None
        assert latest["StorageType"] == "io2"
        assert latest["Iops"] == 1000
        assert latest["AllocatedStorage"] == 100
        assert latest.get("StorageThroughput", 0) == 0
