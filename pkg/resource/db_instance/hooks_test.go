// Copyright Amazon.com Inc. or its affiliates. All Rights Reserved.
//
// Licensed under the Apache License, Version 2.0 (the "License"). You may
// not use this file except in compliance with the License. A copy of the
// License is located at
//
//     http://aws.amazon.com/apache2.0/
//
// or in the "license" file accompanying this file. This file is distributed
// on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either
// express or implied. See the License for the specific language governing
// permissions and limitations under the License.

package db_instance

import (
	"testing"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/stretchr/testify/assert"

	svcapitypes "github.com/aws-controllers-k8s/rds-controller/apis/v1alpha1"
)

// TestSetIAMDatabaseAuthenticationFromStatus validates that a change of
// spec.enableIAMDatabaseAuthentication after creation is visible in the delta
// once the observed state has been copied from the status of the latest
// resource, which sdkFind builds from a copy of the desired resource.
func TestSetIAMDatabaseAuthenticationFromStatus(t *testing.T) {
	tests := []struct {
		name            string
		desired         svcapitypes.DBInstanceSpec
		observed        *bool
		expectDifferent bool
	}{
		{
			name: "enabling after creation is detected",
			desired: svcapitypes.DBInstanceSpec{
				EnableIAMDatabaseAuthentication: aws.Bool(true),
			},
			observed:        aws.Bool(false),
			expectDifferent: true,
		},
		{
			name: "disabling after creation is detected",
			desired: svcapitypes.DBInstanceSpec{
				EnableIAMDatabaseAuthentication: aws.Bool(false),
			},
			observed:        aws.Bool(true),
			expectDifferent: true,
		},
		{
			name: "matching state is not a difference",
			desired: svcapitypes.DBInstanceSpec{
				EnableIAMDatabaseAuthentication: aws.Bool(true),
			},
			observed:        aws.Bool(true),
			expectDifferent: false,
		},
		{
			name:            "unset in the spec is left alone",
			desired:         svcapitypes.DBInstanceSpec{},
			observed:        aws.Bool(true),
			expectDifferent: false,
		},
		{
			name: "cluster members are managed by the DB cluster",
			desired: svcapitypes.DBInstanceSpec{
				DBClusterIdentifier:             aws.String("my-cluster"),
				EnableIAMDatabaseAuthentication: aws.Bool(true),
			},
			observed:        aws.Bool(false),
			expectDifferent: false,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			desired := &resource{
				ko: &svcapitypes.DBInstance{
					Spec: tc.desired,
				},
			}
			latest := &resource{
				ko: desired.ko.DeepCopy(),
			}
			latest.ko.Status.IAMDatabaseAuthenticationEnabled = tc.observed

			setIAMDatabaseAuthenticationFromStatus(desired, latest)

			delta := newResourceDelta(desired, latest)
			assert.Equal(t, tc.expectDifferent, delta.DifferentAt("Spec.EnableIAMDatabaseAuthentication"),
				"unexpected Spec.EnableIAMDatabaseAuthentication delta result for case %q", tc.name)
		})
	}
}

// TestCompareStorageThroughput validates that an explicit storageThroughput
// of 0 matches RDS omitting the field, while other differences still produce
// a delta.
func TestCompareStorageThroughput(t *testing.T) {
	tests := []struct {
		name            string
		desired         *int64
		latest          *int64
		expectDifferent bool
	}{
		{
			name:            "desired 0 and latest missing are equal",
			desired:         aws.Int64(0),
			latest:          nil,
			expectDifferent: false,
		},
		{
			name:            "desired 0 and latest 0 are equal",
			desired:         aws.Int64(0),
			latest:          aws.Int64(0),
			expectDifferent: false,
		},
		{
			name:            "both missing are equal",
			desired:         nil,
			latest:          nil,
			expectDifferent: false,
		},
		{
			name:            "desired missing and latest 125 differ",
			desired:         nil,
			latest:          aws.Int64(125),
			expectDifferent: true,
		},
		{
			name:            "desired 125 and latest missing differ",
			desired:         aws.Int64(125),
			latest:          nil,
			expectDifferent: true,
		},
		{
			name:            "desired 0 and latest 125 differ",
			desired:         aws.Int64(0),
			latest:          aws.Int64(125),
			expectDifferent: true,
		},
		{
			name:            "desired 500 and latest 125 differ",
			desired:         aws.Int64(500),
			latest:          aws.Int64(125),
			expectDifferent: true,
		},
		{
			name:            "matching values are equal",
			desired:         aws.Int64(125),
			latest:          aws.Int64(125),
			expectDifferent: false,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			desired := &resource{
				ko: &svcapitypes.DBInstance{
					Spec: svcapitypes.DBInstanceSpec{StorageThroughput: tc.desired},
				},
			}
			latest := &resource{
				ko: &svcapitypes.DBInstance{
					Spec: svcapitypes.DBInstanceSpec{StorageThroughput: tc.latest},
				},
			}

			delta := newResourceDelta(desired, latest)
			assert.Equal(t, tc.expectDifferent, delta.DifferentAt("Spec.StorageThroughput"),
				"unexpected Spec.StorageThroughput delta result for case %q", tc.name)
		})
	}
}

func TestSetOptionGroupNameFromStatus(t *testing.T) {
	membership := func(name, status string) *svcapitypes.OptionGroupMembership {
		return &svcapitypes.OptionGroupMembership{OptionGroupName: aws.String(name), Status: aws.String(status)}
	}
	tests := []struct {
		name            string
		desired         svcapitypes.DBInstanceSpec
		observed        []*svcapitypes.OptionGroupMembership
		expectDifferent bool
	}{
		{
			name:            "change after creation is detected",
			desired:         svcapitypes.DBInstanceSpec{OptionGroupName: aws.String("og-b")},
			observed:        []*svcapitypes.OptionGroupMembership{membership("og-a", "in-sync")},
			expectDifferent: true,
		},
		{
			name:            "matching state is not a difference",
			desired:         svcapitypes.DBInstanceSpec{OptionGroupName: aws.String("og-a")},
			observed:        []*svcapitypes.OptionGroupMembership{membership("og-a", "in-sync")},
			expectDifferent: false,
		},
		{
			name:            "case only difference is not a difference",
			desired:         svcapitypes.DBInstanceSpec{OptionGroupName: aws.String("OG-A")},
			observed:        []*svcapitypes.OptionGroupMembership{membership("og-a", "in-sync")},
			expectDifferent: false,
		},
		{
			name:    "pending change is not a difference",
			desired: svcapitypes.DBInstanceSpec{OptionGroupName: aws.String("og-b")},
			observed: []*svcapitypes.OptionGroupMembership{
				membership("og-a", "removing"),
				membership("og-b", "applying"),
			},
			expectDifferent: false,
		},
		{
			name:            "unset in the spec is left alone",
			desired:         svcapitypes.DBInstanceSpec{},
			observed:        []*svcapitypes.OptionGroupMembership{membership("default:mysql-8-0", "in-sync")},
			expectDifferent: false,
		},
		{
			name: "cluster members are left alone",
			desired: svcapitypes.DBInstanceSpec{
				DBClusterIdentifier: aws.String("my-cluster"),
				OptionGroupName:     aws.String("og-b"),
			},
			observed:        []*svcapitypes.OptionGroupMembership{membership("og-a", "in-sync")},
			expectDifferent: false,
		},
		{
			name:            "no memberships is not a difference",
			desired:         svcapitypes.DBInstanceSpec{OptionGroupName: aws.String("og-a")},
			expectDifferent: false,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			desired := &resource{ko: &svcapitypes.DBInstance{Spec: tc.desired}}
			latest := &resource{ko: desired.ko.DeepCopy()}
			latest.ko.Status.OptionGroupMemberships = tc.observed

			setOptionGroupNameFromStatus(desired, latest)

			delta := newResourceDelta(desired, latest)
			assert.Equal(t, tc.expectDifferent, delta.DifferentAt("Spec.OptionGroupName"))
		})
	}
}

// TestNewResourceDelta_AvailabilityZone validates that a zone chosen by RDS,
// for example in a Multi-AZ failover, does not lead to an update.
func TestNewResourceDelta_AvailabilityZone(t *testing.T) {
	instance := func(zone *string, multiAZ bool) *resource {
		return &resource{ko: &svcapitypes.DBInstance{Spec: svcapitypes.DBInstanceSpec{
			AvailabilityZone: zone,
			MultiAZ:          aws.Bool(multiAZ),
		}}}
	}
	tests := []struct {
		name    string
		desired *resource
		latest  *resource
	}{
		{
			name:    "failover of a Multi-AZ instance",
			desired: instance(aws.String("us-west-2a"), true),
			latest:  instance(aws.String("us-west-2b"), true),
		},
		{
			name:    "instance made Single-AZ after a failover",
			desired: instance(aws.String("us-west-2a"), false),
			latest:  instance(aws.String("us-west-2b"), false),
		},
		{
			name:    "zone not set in the spec",
			desired: instance(nil, true),
			latest:  instance(aws.String("us-west-2b"), true),
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			delta := newResourceDelta(tt.desired, tt.latest)
			assert.Empty(t, delta.Differences)
		})
	}
}
