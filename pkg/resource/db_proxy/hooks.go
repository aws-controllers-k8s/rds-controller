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

package db_proxy

import (
	"context"
	"errors"
	"fmt"

	ackcompare "github.com/aws-controllers-k8s/runtime/pkg/compare"
	ackrequeue "github.com/aws-controllers-k8s/runtime/pkg/requeue"
	ackrtlog "github.com/aws-controllers-k8s/runtime/pkg/runtime/log"

	svcapitypes "github.com/aws-controllers-k8s/rds-controller/apis/v1alpha1"
	svcsdk "github.com/aws/aws-sdk-go-v2/service/rds"
	svcsdktypes "github.com/aws/aws-sdk-go-v2/service/rds/types"
)

var (
	// TerminalStatuses are the status strings that are terminal states for a
	// DB proxy.
	TerminalStatuses = []string{
		string(svcsdktypes.DBProxyStatusIncompatibleNetwork),
		string(svcsdktypes.DBProxyStatusDeleting),
		string(svcsdktypes.DBProxyStatusSuspending),
	}
)

var (
	requeueWaitWhileDeleting = ackrequeue.NeededAfter(
		errors.New("DB proxy in 'deleting' state, cannot be modified or deleted."),
		ackrequeue.DefaultRequeueAfterDuration,
	)
)

// requeueWaitUntilCanModify returns a `ackrequeue.RequeueNeededAfter` struct
// explaining the DB proxy cannot be modified until it reaches an available
// status.
func requeueWaitUntilCanModify(r *resource) *ackrequeue.RequeueNeededAfter {
	if r.ko.Status.Status == nil {
		return nil
	}
	status := *r.ko.Status.Status
	msg := fmt.Sprintf(
		"DB proxy in '%s' state, cannot be modified until '%s'.",
		status, svcsdktypes.DBProxyStatusAvailable,
	)
	return ackrequeue.NeededAfter(
		errors.New(msg),
		ackrequeue.DefaultRequeueAfterDuration,
	)
}

// proxyHasTerminalStatus returns whether the supplied DB proxy is in a
// terminal state
func proxyHasTerminalStatus(r *resource) bool {
	if r.ko.Status.Status == nil {
		return false
	}
	dbis := *r.ko.Status.Status
	for _, s := range TerminalStatuses {
		if dbis == s {
			return true
		}
	}
	return false
}

// proxyAvailable returns true if the supplied DB proxy is in an
// available status
func proxyAvailable(r *resource) bool {
	if r.ko.Status.Status == nil {
		return false
	}
	dbis := *r.ko.Status.Status
	return dbis == string(svcsdktypes.DBProxyStatusAvailable)
}

// proxyCreating returns true if the supplied DB proxy is in the process
// of being created
func proxyCreating(r *resource) bool {
	if r.ko.Status.Status == nil {
		return false
	}
	dbis := *r.ko.Status.Status
	return dbis == string(svcsdktypes.DBProxyStatusCreating)
}

// proxyDeleting returns true if the supplied DB proxy is in the process
// of being deleted
func proxyDeleting(r *resource) bool {
	if r.ko.Status.Status == nil {
		return false
	}
	dbis := *r.ko.Status.Status
	return dbis == string(svcsdktypes.DBProxyStatusDeleting)
}

// customPreCompare compares DefaultAuthScheme, EndpointNetworkType and
// TargetConnectionNetworkType, which generator.yaml leaves out of the generated
// compare. RDS assigns each of them when it is omitted, so a difference counts
// only when the desired(a) value is set. A DBProxy whose spec does not have
// them yet, such as one created before they were added, gets no ModifyDBProxy
// for them.
func customPreCompare(delta *ackcompare.Delta, a *resource, b *resource) {
	addIfSetAndDifferent(delta, "Spec.DefaultAuthScheme", a.ko.Spec.DefaultAuthScheme, b.ko.Spec.DefaultAuthScheme)
	addIfSetAndDifferent(delta, "Spec.EndpointNetworkType", a.ko.Spec.EndpointNetworkType, b.ko.Spec.EndpointNetworkType)
	addIfSetAndDifferent(delta, "Spec.TargetConnectionNetworkType", a.ko.Spec.TargetConnectionNetworkType, b.ko.Spec.TargetConnectionNetworkType)
}

func addIfSetAndDifferent(delta *ackcompare.Delta, path string, a *string, b *string) {
	if a != nil && (b == nil || *a != *b) {
		delta.Add(path, a, b)
	}
}

// setEmptyAuthForIAMAuth makes an unset Spec.Auth remove the auth entries a
// proxy still has once it uses DefaultAuthScheme IAM_AUTH, which needs none.
// ModifyDBProxy keeps the existing entries when Auth is omitted, and the
// controller would then write them back into the spec. An empty Auth list
// removes them, as `auth: []` in the spec does.
func setEmptyAuthForIAMAuth(
	desired *resource,
	latest *resource,
	input *svcsdk.ModifyDBProxyInput,
) {
	if desired.ko.Spec.Auth != nil || len(latest.ko.Spec.Auth) == 0 {
		return
	}
	scheme := desired.ko.Spec.DefaultAuthScheme
	if scheme == nil {
		scheme = latest.ko.Spec.DefaultAuthScheme
	}
	if scheme == nil || *scheme != string(svcsdktypes.DefaultAuthSchemeIamAuth) {
		return
	}
	input.Auth = []svcsdktypes.UserAuthConfig{}
}

// syncTags keeps the resource's tags in sync
//
// NOTE(jaypipes): RDS' Tagging APIs differ from other AWS APIs in the
// following ways:
//
//  1. The names of the tagging API operations are different. Other APIs use the
//     Tagris `ListTagsForResource`, `TagResource` and `UntagResource` API
//     calls. RDS uses `ListTagsForResource`, `AddTagsToResource` and
//     `RemoveTagsFromResource`.
//
//  2. Even though the name of the `ListTagsForResource` API call is the same,
//     the structure of the input and the output are different from other APIs.
//     For the input, instead of a `ResourceArn` field, RDS names the field
//     `ResourceName`, but actually expects an ARN, not the proxy
//     name.  This is the same for the `AddTagsToResource` and
//     `RemoveTagsFromResource` input shapes. For the output shape, the field is
//     called `TagList` instead of `Tags` but is otherwise the same struct with
//     a `Key` and `Value` member field.
func (rm *resourceManager) syncTags(
	ctx context.Context,
	desired *resource,
	latest *resource,
) (err error) {
	rlog := ackrtlog.FromContext(ctx)
	exit := rlog.Trace("rm.syncTags")
	defer func() { exit(err) }()

	arn := (*string)(latest.ko.Status.ACKResourceMetadata.ARN)

	from, fromOrder := convertToOrderedACKTags(latest.ko.Spec.Tags)
	to, toOrder := convertToOrderedACKTags(desired.ko.Spec.Tags)
	added, _, removed := ackcompare.GetTagsDifference(from, to)
	toAdd := fromACKTags(added, toOrder)
	toDelete := make([]string, 0, len(removed))
	for _, t := range fromACKTags(removed, fromOrder) {
		toDelete = append(toDelete, *t.Key)
	}

	if len(toDelete) > 0 {
		rlog.Debug("removing tags from proxy", "tags", toDelete)
		_, err = rm.sdkapi.RemoveTagsFromResource(
			ctx,
			&svcsdk.RemoveTagsFromResourceInput{
				ResourceName: arn,
				TagKeys:      toDelete,
			},
		)
		rm.metrics.RecordAPICall("UPDATE", "RemoveTagsFromResource", err)
		if err != nil {
			return err
		}
	}

	// NOTE(jaypipes): According to the RDS API documentation, adding a tag
	// with a new value overwrites any existing tag with the same key. So, we
	// don't need to do anything to "update" a Tag. Simply including it in the
	// AddTagsToResource call is enough.
	if len(toAdd) > 0 {
		rlog.Debug("adding tags to proxy", "tags", toAdd)
		_, err = rm.sdkapi.AddTagsToResource(
			ctx,
			&svcsdk.AddTagsToResourceInput{
				ResourceName: arn,
				Tags:         sdkTagsFromResourceTags(toAdd),
			},
		)
		rm.metrics.RecordAPICall("UPDATE", "AddTagsToResource", err)
		if err != nil {
			return err
		}
	}
	return nil
}

// getTags retrieves the resource's associated tags
func (rm *resourceManager) getTags(
	ctx context.Context,
	resourceARN string,
) ([]*svcapitypes.Tag, error) {
	resp, err := rm.sdkapi.ListTagsForResource(
		ctx,
		&svcsdk.ListTagsForResourceInput{
			ResourceName: &resourceARN,
		},
	)
	rm.metrics.RecordAPICall("GET", "ListTagsForResource", err)
	if err != nil {
		return nil, err
	}
	tags := make([]*svcapitypes.Tag, 0, len(resp.TagList))
	for _, tag := range resp.TagList {
		tags = append(tags, &svcapitypes.Tag{
			Key:   tag.Key,
			Value: tag.Value,
		})
	}
	return tags, nil
}

// sdkTagsFromResourceTags transforms a *svcapitypes.Tag array to a *svcsdk.Tag
// array.
func sdkTagsFromResourceTags(
	rTags []*svcapitypes.Tag,
) []svcsdktypes.Tag {
	tags := make([]svcsdktypes.Tag, len(rTags))
	for i := range rTags {
		tags[i] = svcsdktypes.Tag{
			Key:   rTags[i].Key,
			Value: rTags[i].Value,
		}
	}
	return tags
}
