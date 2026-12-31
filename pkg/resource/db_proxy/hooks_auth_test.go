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
	"net/url"
	"testing"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/stretchr/testify/assert"

	svcapitypes "github.com/aws-controllers-k8s/rds-controller/apis/v1alpha1"
)

const testModifyDBProxyResponse = `<ModifyDBProxyResponse xmlns="http://rds.amazonaws.com/doc/2014-10-31/"><ModifyDBProxyResult><DBProxy><DBProxyName>test-proxy</DBProxyName><DBProxyArn>` + testProxyARN + `</DBProxyArn><Status>modifying</Status><DefaultAuthScheme>IAM_AUTH</DefaultAuthScheme></DBProxy></ModifyDBProxyResult><ResponseMetadata><RequestId>test-request-id</RequestId></ResponseMetadata></ModifyDBProxyResponse>`

// modifyRequest returns the recorded ModifyDBProxy request, or nil.
func modifyRequest(client *stubHTTPClient) url.Values {
	for _, form := range client.requests {
		if form.Get("Action") == "ModifyDBProxy" {
			return form
		}
	}
	return nil
}

func TestDeltaServiceDefaults(t *testing.T) {
	tests := []struct {
		name    string
		desired *string
		want    bool
	}{
		{name: "unset is unchanged", desired: nil, want: false},
		{name: "set and equal is unchanged", desired: aws.String("NONE"), want: false},
		{name: "set and different is a difference", desired: aws.String("IAM_AUTH"), want: true},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			desired := newTestProxy(nil)
			desired.ko.Spec.DefaultAuthScheme = tt.desired
			latest := newTestProxy(nil)
			latest.ko.Spec.DefaultAuthScheme = aws.String("NONE")
			latest.ko.Spec.EndpointNetworkType = aws.String("IPV4")
			latest.ko.Spec.TargetConnectionNetworkType = aws.String("IPV4")

			delta := newResourceDelta(desired, latest)

			assert.Equal(t, tt.want, delta.DifferentAt("Spec.DefaultAuthScheme"))
			if tt.want {
				assert.Len(t, delta.Differences, 1)
			} else {
				assert.Empty(t, delta.Differences)
			}
			// The desired object is the base of the spec patch, so the compare
			// must not fill it in from latest.
			assert.Equal(t, tt.desired, desired.ko.Spec.DefaultAuthScheme)
			assert.Nil(t, desired.ko.Spec.EndpointNetworkType)
			assert.Nil(t, desired.ko.Spec.TargetConnectionNetworkType)
		})
	}
}

func TestSdkUpdateUnsetAuth(t *testing.T) {
	secretAuth := []*svcapitypes.UserAuthConfig{{
		AuthScheme: aws.String("SECRETS"),
		SecretARN:  aws.String("arn:aws:secretsmanager:us-east-1:123456789012:secret:test"),
	}}
	tests := []struct {
		name          string
		desiredScheme string
		wantEmptyAuth bool
	}{
		{name: "IAM_AUTH removes remaining entries", desiredScheme: "IAM_AUTH", wantEmptyAuth: true},
		{name: "NONE leaves entries alone", desiredScheme: "NONE", wantEmptyAuth: false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			client := &stubHTTPClient{
				responses: map[string]string{"ModifyDBProxy": testModifyDBProxyResponse},
			}
			rm := newTestResourceManager(client)
			desired := newTestProxy(nil)
			desired.ko.Spec.DefaultAuthScheme = aws.String(tt.desiredScheme)
			latest := newTestProxy(nil)
			latest.ko.Spec.DefaultAuthScheme = aws.String("IAM_AUTH")
			if tt.desiredScheme == "IAM_AUTH" {
				latest.ko.Spec.DefaultAuthScheme = aws.String("NONE")
			}
			latest.ko.Spec.Auth = secretAuth

			_, err := rm.sdkUpdate(context.Background(), desired, latest, newResourceDelta(desired, latest))

			assert.NoError(t, err)
			form := modifyRequest(client)
			if assert.NotNil(t, form) {
				assert.Equal(t, tt.wantEmptyAuth, form.Has("Auth"))
				assert.Empty(t, form.Get("Auth"))
				assert.False(t, form.Has("Auth.member.1.SecretArn"))
			}
		})
	}
}
