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

"""Integration tests for the RDS API DBCluster resource
"""

import time
import logging

import pytest
from acktest.k8s import resource as k8s
from acktest.resources import random_suffix_name
from e2e import (CRD_GROUP, CRD_VERSION, condition, db_cluster, db_instance,
                 db_parameter_group, load_rds_resource, service_marker, tag)
from e2e.fixtures import k8s_secret
from e2e.replacement_values import REPLACEMENT_VALUES

logger = logging.getLogger(__name__)

RESOURCE_PLURAL = 'dbclusters'

DELETE_WAIT_AFTER_SECONDS = 120

# Time we wait after resource becoming available in RDS and checking the CR's
# Status has been updated.
#
# NOTE(jaypipes): I have witnessed DB clusters transition from creating ->
# available -> creating again :(
#
# This is rare, but seems to be when RDS schedules a snapshot shortly after a
# DB cluster is created. The cluster gets to 'available', then RDS pauses the
# DB cluster, does some sort of snapshotting operation, then unpauses the DB
# cluster. It seems that during this unpausing operation, the DB cluster's
# status gets set back to 'creating' again.
#
# Unfortunately, because Aurora serverless doesn't emit Events for creation and
# deletion like it does for DB instances, this is difficult, if not impossible,
# to gather data on. Setting the check wait seconds here to 2 minutes since I
# believe this whole "pause-then-snapshot-then-unpause" thing only takes about
# a minute until the DB cluster status settles into an 'available' state.
CHECK_STATUS_WAIT_SECONDS = 60*2

MODIFY_WAIT_AFTER_SECONDS = 20

# A major version upgrade of an Aurora PostgreSQL cluster takes considerably
# longer than a normal modification, since Aurora snapshots and clones the
# cluster volume before running pg_upgrade.
MAJOR_UPGRADE_TIMEOUT_SECONDS = 60*30

MAX_WAIT_FOR_SYNCED_MINUTES = 20

# Must be a valid major version upgrade target for the engine version in
# db_cluster_aurora_postgres.yaml. To refresh:
#   aws rds describe-db-engine-versions --engine aurora-postgresql \
#     --engine-version <current> \
#     --query 'DBEngineVersions[].ValidUpgradeTarget[?IsMajorVersionUpgrade==`true`].EngineVersion'
MAJOR_UPGRADE_ENGINE_VERSION = "15.18"

# MUP == Master user password...
MUP_NS = "default"
MUP_SEC_NAME = "dbclustersecrets"
MUP_SEC_KEY = "master_user_password"
MUP_SEC_VAL = "secretpass123456"
MUP_SEC_CLUSTER_NAME_PREFIX = "dbclustersecrets"


@pytest.fixture
def aurora_mysql_cluster(k8s_secret):
    db_cluster_id = random_suffix_name("my-aurora-mysql", 20)
    db_name = "mydb"
    secret = k8s_secret(
        MUP_NS,
        random_suffix_name(MUP_SEC_CLUSTER_NAME_PREFIX, 24),
        MUP_SEC_KEY,
        MUP_SEC_VAL,
    )

    replacements = REPLACEMENT_VALUES.copy()
    replacements['COPY_TAGS_TO_SNAPSHOT'] = "False"
    replacements["DB_CLUSTER_ID"] = db_cluster_id
    replacements["DB_NAME"] = db_name
    replacements["MASTER_USER_PASS_SECRET_NAMESPACE"] = secret.ns
    replacements["MASTER_USER_PASS_SECRET_NAME"] = secret.name
    replacements["MASTER_USER_PASS_SECRET_KEY"] = secret.key

    resource_data = load_rds_resource(
        "db_cluster_mysql_serverless",
        additional_replacements=replacements,
    )

    ref = k8s.CustomResourceReference(
        CRD_GROUP, CRD_VERSION, RESOURCE_PLURAL,
        db_cluster_id, namespace="default",
    )
    k8s.create_custom_resource(ref, resource_data)
    cr = k8s.wait_resource_consumed_by_controller(ref)

    assert cr is not None
    assert 'status' in cr
    assert 'status' in cr['status']
    assert cr['status']['status'] == 'creating'
    condition.assert_not_synced(ref)

    yield (ref, cr, db_cluster_id)

    # Try to delete, if doesn't already exist
    try:
        _, deleted = k8s.delete_custom_resource(ref, 3, 10)
        assert deleted
        time.sleep(DELETE_WAIT_AFTER_SECONDS)
    except:
        pass

    db_cluster.wait_until_deleted(db_cluster_id)

@pytest.fixture(scope="module")
def aurora_postgres_cluster(k8s_secret):
    db_cluster_id = random_suffix_name("my-aurora-postgres", 32)
    secret = k8s_secret(
        MUP_NS,
        random_suffix_name("clustersecret", 32),
        MUP_SEC_KEY,
        MUP_SEC_VAL,
    )

    resource_data = load_rds_resource(
        "db_cluster_aurora_postgres",
        additional_replacements={
            "DB_CLUSTER_ID": db_cluster_id,
            "MASTER_USER_PASS_SECRET_NAMESPACE": secret.ns,
            "MASTER_USER_PASS_SECRET_NAME": secret.name,
            "MASTER_USER_PASS_SECRET_KEY": secret.key,
        },
    )

    ref = k8s.CustomResourceReference(
        CRD_GROUP, CRD_VERSION, RESOURCE_PLURAL,
        db_cluster_id, namespace="default",
    )
    k8s.create_custom_resource(ref, resource_data)
    cr = k8s.wait_resource_consumed_by_controller(ref)
    
    assert cr is not None
    assert 'status' in cr
    assert 'status' in cr['status']
    assert cr['status']['status'] == 'creating'
    condition.assert_not_synced(ref)

    yield (ref, cr, db_cluster_id, secret.name)

    # Try to delete, if doesn't already exist
    try:
        _, deleted = k8s.delete_custom_resource(ref, 3, 10)
        assert deleted
        time.sleep(DELETE_WAIT_AFTER_SECONDS)
    except:
        pass

    db_cluster.wait_until_deleted(db_cluster_id)

@pytest.fixture(scope="module")
def aurora_postgres_cluster_log_exports(k8s_secret):
    db_cluster_id = random_suffix_name("my-aurora-postgres-log-exports", 35)
    secret = k8s_secret(
        MUP_NS,
        f"{MUP_SEC_NAME}-postgres-{db_cluster_id}",
        MUP_SEC_KEY,
        MUP_SEC_VAL,
    )

    resource_data = load_rds_resource(
        "db_cluster_aurora_postgres_log_exports",
        additional_replacements={
            "DB_CLUSTER_ID": db_cluster_id,
            "MASTER_USER_PASS_SECRET_NAMESPACE": secret.ns,
            "MASTER_USER_PASS_SECRET_NAME": secret.name,
            "MASTER_USER_PASS_SECRET_KEY": secret.key,
        },
    )

    ref = k8s.CustomResourceReference(
        CRD_GROUP, CRD_VERSION, RESOURCE_PLURAL,
        db_cluster_id, namespace="default",
    )
    k8s.create_custom_resource(ref, resource_data)
    cr = k8s.wait_resource_consumed_by_controller(ref)

    assert cr is not None
    assert 'status' in cr
    assert 'status' in cr['status']
    assert cr['status']['status'] == 'creating'
    condition.assert_not_synced(ref)

    yield (ref, cr, db_cluster_id)

    # Try to delete, if doesn't already exist
    try:
        _, deleted = k8s.delete_custom_resource(ref, 3, 10)
        assert deleted
        time.sleep(DELETE_WAIT_AFTER_SECONDS)
    except:
        pass

    db_cluster.wait_until_deleted(db_cluster_id)

@pytest.fixture
def aurora_postgres15_parameter_group():
    pg_name = random_suffix_name("pg-aurora-pg15", 24)

    replacements = REPLACEMENT_VALUES.copy()
    replacements["DB_PARAMETER_GROUP_NAME"] = pg_name
    replacements["DB_PARAMETER_GROUP_DESC"] = "Aurora PG 15 instance params"

    resource_data = load_rds_resource(
        "db_parameter_group_aurora_postgresql15",
        additional_replacements=replacements,
    )

    ref = k8s.CustomResourceReference(
        CRD_GROUP, CRD_VERSION, 'dbparametergroups',
        pg_name, namespace="default",
    )
    k8s.create_custom_resource(ref, resource_data)
    cr = k8s.wait_resource_consumed_by_controller(ref)
    assert cr is not None
    assert k8s.wait_on_condition(ref, "ACK.ResourceSynced", "True", wait_periods=10)

    yield (ref, pg_name)

    try:
        _, deleted = k8s.delete_custom_resource(ref, 3, 10)
        assert deleted
        time.sleep(MODIFY_WAIT_AFTER_SECONDS)
    except:
        pass

    db_parameter_group.wait_until_deleted(pg_name)


@pytest.fixture
def aurora_postgres_cluster_with_instance(k8s_secret, aurora_postgres15_parameter_group):
    _, pg_name = aurora_postgres15_parameter_group
    db_cluster_id = random_suffix_name("my-aurora-pg-upgrade", 32)
    db_instance_id = random_suffix_name("my-aurora-pg-upgrade-inst", 32)
    secret = k8s_secret(
        MUP_NS,
        random_suffix_name("clustersecret", 32),
        MUP_SEC_KEY,
        MUP_SEC_VAL,
    )

    cluster_data = load_rds_resource(
        "db_cluster_aurora_postgres",
        additional_replacements={
            "DB_CLUSTER_ID": db_cluster_id,
            "MASTER_USER_PASS_SECRET_NAMESPACE": secret.ns,
            "MASTER_USER_PASS_SECRET_NAME": secret.name,
            "MASTER_USER_PASS_SECRET_KEY": secret.key,
        },
    )
    cluster_ref = k8s.CustomResourceReference(
        CRD_GROUP, CRD_VERSION, RESOURCE_PLURAL,
        db_cluster_id, namespace="default",
    )
    instance_data = load_rds_resource(
        "db_instance_aurora_postgres",
        additional_replacements={
            "DB_INSTANCE_ID": db_instance_id,
            "DB_CLUSTER_ID": db_cluster_id,
        },
    )
    instance_ref = k8s.CustomResourceReference(
        CRD_GROUP, CRD_VERSION, 'dbinstances',
        db_instance_id, namespace="default",
    )

    k8s.create_custom_resource(cluster_ref, cluster_data)
    try:
        assert k8s.wait_resource_consumed_by_controller(cluster_ref) is not None
        k8s.create_custom_resource(instance_ref, instance_data)
        assert k8s.wait_resource_consumed_by_controller(instance_ref) is not None
        db_instance.wait_until(
            db_instance_id,
            db_instance.status_matches('available'),
        )
    except:
        _delete_cluster_with_instance(
            cluster_ref, db_cluster_id, instance_ref, db_instance_id,
        )
        raise

    yield (cluster_ref, db_cluster_id, db_instance_id, pg_name)

    _delete_cluster_with_instance(
        cluster_ref, db_cluster_id, instance_ref, db_instance_id,
    )


def _delete_cluster_with_instance(cluster_ref, db_cluster_id, instance_ref, db_instance_id):
    try:
        k8s.delete_custom_resource(instance_ref, 3, 10)
    except:
        pass
    db_instance.wait_until_deleted(db_instance_id)

    try:
        k8s.delete_custom_resource(cluster_ref, 3, 10)
        time.sleep(DELETE_WAIT_AFTER_SECONDS)
    except:
        pass
    db_cluster.wait_until_deleted(db_cluster_id)


@service_marker
@pytest.mark.target
class TestDBCluster:
    def test_crud_mysql_serverless(
            self, aurora_mysql_cluster,
    ):
        ref, cr, db_cluster_id = aurora_mysql_cluster

        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )

        time.sleep(CHECK_STATUS_WAIT_SECONDS)

        # Before we update the DBCluster CR below, let's check to see that the
        # Status field in the CR has been updated to something other than
        # 'creating', which is what is set after the initial creation.  The
        # CR's `Status.Status` should be updated because the CR is requeued on
        # successful reconciliation loops and subsequent reconciliation loops
        # call ReadOne and should update the CR's Status with the latest
        # observed information.
        # https://github.com/aws-controllers-k8s/community/issues/923
        cr = k8s.get_resource(ref)
        assert cr is not None
        assert 'status' in cr
        assert 'status' in cr['status']
        assert cr['status']['status'] != 'creating'
        condition.assert_synced(ref)

        # We're now going to modify the CopyTagsToSnapshot field of the DB
        # instance, wait some time and verify that the RDS server-side resource
        # shows the new value of the field.
        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        assert latest['CopyTagsToSnapshot'] == False
        updates = {
            "spec": {"copyTagsToSnapshot": True},
        }
        k8s.patch_custom_resource(ref, updates)
        time.sleep(MODIFY_WAIT_AFTER_SECONDS)

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        assert latest['CopyTagsToSnapshot'] == True

        arn = latest['DBClusterArn']
        expect_tags = [
            {"Key": "environment", "Value": "dev"}
        ]
        latest_tags = tag.clean(db_cluster.get_tags(arn))
        assert expect_tags == latest_tags

        # OK, now let's update the tag set and check that the tags are
        # updated accordingly.
        new_tags = [
            {
                "key": "environment",
                "value": "prod",
            }
        ]
        updates = {
            "spec": {"tags": new_tags},
        }
        k8s.patch_custom_resource(ref, updates)
        time.sleep(MODIFY_WAIT_AFTER_SECONDS)

        latest_tags = tag.clean(db_cluster.get_tags(arn))
        after_update_expected_tags = [
            {
                "Key": "environment",
                "Value": "prod",
            }
        ]
        assert latest_tags == after_update_expected_tags

    def test_aurora_no_allocated_storage_writeback(
            self, aurora_postgres_cluster,
    ):
        ref, _, db_cluster_id, _ = aurora_postgres_cluster
        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )

        time.sleep(CHECK_STATUS_WAIT_SECONDS)

        cr = k8s.get_resource(ref)
        assert cr is not None
        assert cr['spec'].get('allocatedStorage') is None
        condition.assert_synced(ref)

    def test_flip_enable_iam_db_authn(
            self, aurora_postgres_cluster,
    ):
        ref, _, db_cluster_id, _ = aurora_postgres_cluster
        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )

        current = db_cluster.get(db_cluster_id)
        assert current is not None
        assert current["IAMDatabaseAuthenticationEnabled"] == False
        k8s.patch_custom_resource(
            ref,
            {"spec": {"enableIAMDatabaseAuthentication": True}},
        )

        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.AttributeMatcher("IAMDatabaseAuthenticationEnabled", True),
        )

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        assert latest["IAMDatabaseAuthenticationEnabled"] == True

        assert latest["AutoMinorVersionUpgrade"] == False
        k8s.patch_custom_resource(
            ref,
            {"spec": {"autoMinorVersionUpgrade": True}},
        )

        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.AttributeMatcher("AutoMinorVersionUpgrade", True),
        )

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        assert latest["AutoMinorVersionUpgrade"] == True

    def test_enable_cloudwatch_logs_exports(
        self, aurora_postgres_cluster,
    ):
        ref, _, db_cluster_id, _ = aurora_postgres_cluster
        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )

        current = db_cluster.get(db_cluster_id)
        assert current is not None
        enabledCloudwatchLogsExports = current.get("EnabledCloudwatchLogsExports",None)
        assert enabledCloudwatchLogsExports is None
        k8s.patch_custom_resource(
            ref,
            {"spec": {"enableCloudwatchLogsExports": ["postgresql"]}},
        )

        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.AttributeMatcher("EnabledCloudwatchLogsExports", ["postgresql"]),
        )

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        assert latest["EnabledCloudwatchLogsExports"] == ["postgresql"]

    def test_disable_cloudwatch_logs_exports(
        self, aurora_postgres_cluster_log_exports,
    ):
        ref, _, db_cluster_id = aurora_postgres_cluster_log_exports
        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )

        current = db_cluster.get(db_cluster_id)
        assert current is not None

        enabledCloudwatchLogsExports = current.get("EnabledCloudwatchLogsExports", None)
        assert enabledCloudwatchLogsExports is not None
        assert enabledCloudwatchLogsExports == ["postgresql"]
        
        k8s.patch_custom_resource(
            ref,
            {"spec": {"enableCloudwatchLogsExports": []}},
        )

        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches("available"),
        )

        time.sleep(MODIFY_WAIT_AFTER_SECONDS)

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None

        enabledCloudwatchLogsExportsLatest = latest.get("EnabledCloudwatchLogsExports", None)
        assert enabledCloudwatchLogsExportsLatest is None

    def test_update_dbcluster_password(
            self, aurora_postgres_cluster, k8s_secret,
    ):
        ref, _, db_cluster_id, secret_name = aurora_postgres_cluster
        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )
        cr = k8s.get_resource(ref)
        assert cr is not None
        lastAppliedSecretRef = cr['metadata']['annotations']['rds.services.k8s.aws/last-applied-secret-reference']
        assert lastAppliedSecretRef == f"{MUP_NS}/{secret_name}.{MUP_SEC_KEY}"
        
        new_secret = k8s_secret(
            MUP_NS,
            f"{MUP_SEC_NAME}-postgres-{db_cluster_id}-2",
            MUP_SEC_KEY,
            MUP_SEC_VAL,
        )
        assert k8s.wait_on_condition(ref, "ACK.ResourceSynced", "True", wait_periods=20)

        updates = {
            "spec": {
                "masterUserPassword": {
                    "name": new_secret.name,
                    "namespace": new_secret.ns,
                    "key": new_secret.key,
                },
            },
        }
        
        k8s.patch_custom_resource(ref, updates)
        time.sleep(35)

        condition.assert_synced(ref)
        cr = k8s.get_resource(ref)
        
        assert cr is not None
        assert 'status' in cr
        assert 'status' in cr['status']
        assert cr['status']['status'] == 'available'

        lastAppliedSecretRef = cr['metadata']['annotations']['rds.services.k8s.aws/last-applied-secret-reference']
        assert lastAppliedSecretRef == f"{new_secret.ns}/{new_secret.name}.{new_secret.key}"

    def test_restore_cluster_to_latest_point_in_time(
            self, k8s_secret
    ):
        source_db_cluster_id = random_suffix_name("my-aurora-postgres-clone", 32)
        db_cluster_id = random_suffix_name("my-aurora-postgres-clone", 32)
        secret = k8s_secret(
            MUP_NS,
            random_suffix_name("clustersecret", 32),
            MUP_SEC_KEY,
            MUP_SEC_VAL,
        )
        resource_data = load_rds_resource(
            "db_cluster_aurora_postgres_clone",
            additional_replacements={
                    "DB_CLUSTER_ID": db_cluster_id,
                    "MASTER_USER_PASS_SECRET_NAMESPACE": secret.ns,
                    "MASTER_USER_PASS_SECRET_NAME": secret.name,
                    "MASTER_USER_PASS_SECRET_KEY": secret.key,
                    "SOURCE_DB_CLUSTER_ID": source_db_cluster_id,
                    "RESTORE_TYPE": "copy-on-write",
                    "USE_LATEST_RESTORABLE_TIME": "true",
            },
        )

        ref = k8s.CustomResourceReference(
            CRD_GROUP, CRD_VERSION, RESOURCE_PLURAL,
            db_cluster_id, namespace="default",
        )
        k8s.create_custom_resource(ref, resource_data)
        cr = k8s.wait_resource_consumed_by_controller(ref)

        assert cr is not None
        assert 'status' in cr
        assert 'conditions' in cr['status']
        assert 'DBClusterNotFoundFault' in cr['status']['conditions'][0]['message']

        try:
            _, deleted = k8s.delete_custom_resource(ref, 3, 10)
            assert deleted
            time.sleep(DELETE_WAIT_AFTER_SECONDS)
        except:
            pass

        db_cluster.wait_until_deleted(db_cluster_id)

    def test_enable_advanced_database_insights(
        self, aurora_postgres_cluster,
    ):
        ref, _, db_cluster_id, _ = aurora_postgres_cluster
        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )

        current = db_cluster.get(db_cluster_id)
        assert current is not None

        databaseInsightsMode = current.get("DatabaseInsightsMode", None)
        enabledPerformanceInsights = current.get("PerformanceInsightsEnabled", None)
        performanceInsightsRetentionPeriod = current.get("PerformanceInsightsRetentionPeriod", None)
        assert databaseInsightsMode == "standard"
        assert enabledPerformanceInsights is None
        assert performanceInsightsRetentionPeriod is None

        k8s.patch_custom_resource(
            ref,
            {
                "spec": {
                    "databaseInsightsMode": "advanced"
                    ,"enablePerformanceInsights": True
                    ,"performanceInsightsRetentionPeriod": 465
                }
            },
        )

        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.AttributeMatcher("DatabaseInsightsMode", "advanced"),
        )

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        assert latest["DatabaseInsightsMode"] == "advanced"
        assert latest["PerformanceInsightsEnabled"] == True
        assert latest["PerformanceInsightsRetentionPeriod"] == 465

    def test_add_serverless_v2_scaling_configuration(
        self, aurora_postgres_cluster,
    ):
        # Regression test for aws-controllers-k8s/community#3036: adding
        # serverlessV2ScalingConfiguration to a DBCluster that previously had
        # none (nil->populated) must actually reach AWS and converge, rather
        # than sending an empty ServerlessV2ScalingConfiguration{} that AWS
        # treats as no-change (silent, permanent ACK.ResourceSynced=False loop).
        ref, _, db_cluster_id, _ = aurora_postgres_cluster
        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )

        # Precondition: the cluster was created with NO SV2SC.
        current = db_cluster.get(db_cluster_id)
        assert current is not None
        assert current.get("ServerlessV2ScalingConfiguration") is None

        # First-time add of the field via a spec patch.
        expected_min = 0.5
        expected_max = 2.0
        k8s.patch_custom_resource(
            ref,
            {
                "spec": {
                    "serverlessV2ScalingConfiguration": {
                        "minCapacity": expected_min,
                        "maxCapacity": expected_max,
                    }
                }
            },
        )

        # The change must land at AWS (describe returns non-null SV2SC with the
        # expected min/max). Before the fix this never converges.
        def sv2sc_applied(record):
            if record is None:
                return False
            cfg = record.get("ServerlessV2ScalingConfiguration")
            return (
                cfg is not None
                and cfg.get("MinCapacity") == expected_min
                and cfg.get("MaxCapacity") == expected_max
            )

        db_cluster.wait_until(db_cluster_id, sv2sc_applied)

        # And the resource must settle back to Synced=True (loop closed).
        assert k8s.wait_on_condition(
            ref, "ACK.ResourceSynced", "True", wait_periods=30,
        )

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        cfg = latest.get("ServerlessV2ScalingConfiguration")
        assert cfg is not None
        assert cfg["MinCapacity"] == expected_min
        assert cfg["MaxCapacity"] == expected_max

        
        expected_min_2 = 0
        expected_max_2 = 2.0
        expected_seconds = 3600
        k8s.patch_custom_resource(
            ref,
            {
                "spec": {
                    "serverlessV2ScalingConfiguration": {
                        "minCapacity": expected_min_2,
                        "maxCapacity": expected_max_2,
                        "secondsUntilAutoPause": expected_seconds,
                    }
                }
            },
        )

        def autopause_applied(record):
            if record is None:
                return False
            cfg = record.get("ServerlessV2ScalingConfiguration")
            return (
                cfg is not None
                and cfg.get("MinCapacity") == expected_min_2
                and cfg.get("MaxCapacity") == expected_max_2
                and cfg.get("SecondsUntilAutoPause") == expected_seconds
            )

        db_cluster.wait_until(db_cluster_id, autopause_applied)

        # The resource must settle back to Synced=True (loop closed).
        assert k8s.wait_on_condition(
            ref, "ACK.ResourceSynced", "True", wait_periods=30,
        )

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        cfg = latest.get("ServerlessV2ScalingConfiguration")
        assert cfg is not None
        assert cfg["MinCapacity"] == expected_min_2
        assert cfg["MaxCapacity"] == expected_max_2
        assert cfg["SecondsUntilAutoPause"] == expected_seconds

    def test_major_version_upgrade_with_instance_parameter_group(
        self, aurora_postgres_cluster_with_instance,
    ):
        ref, db_cluster_id, db_instance_id, pg_name = aurora_postgres_cluster_with_instance

        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.status_matches('available'),
        )

        current = db_cluster.get(db_cluster_id)
        assert current is not None
        assert not current["EngineVersion"].startswith("15.")

        k8s.patch_custom_resource(
            ref,
            {
                "spec": {
                    "engineVersion": MAJOR_UPGRADE_ENGINE_VERSION,
                    "dbInstanceParameterGroupName": pg_name,
                },
            },
        )
        assert k8s.wait_on_condition(ref, "ACK.ResourceSynced", "False", wait_periods=3)

        db_cluster.wait_until(
            db_cluster_id,
            db_cluster.AttributeMatcher("EngineVersion", MAJOR_UPGRADE_ENGINE_VERSION),
            timeout_seconds=MAJOR_UPGRADE_TIMEOUT_SECONDS,
        )

        assert k8s.wait_on_condition(
            ref, "ACK.ResourceSynced", "True",
            wait_periods=MAX_WAIT_FOR_SYNCED_MINUTES,
        )

        latest = db_cluster.get(db_cluster_id)
        assert latest is not None
        assert latest["EngineVersion"] == MAJOR_UPGRADE_ENGINE_VERSION

        instance = db_instance.get(db_instance_id)
        assert instance is not None
        assert instance["EngineVersion"] == MAJOR_UPGRADE_ENGINE_VERSION
        assert [g["DBParameterGroupName"] for g in instance["DBParameterGroups"]] == [pg_name]
