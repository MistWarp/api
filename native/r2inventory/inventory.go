package r2inventory

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/credentials"
	"github.com/aws/aws-sdk-go-v2/service/s3"
	"github.com/aws/aws-sdk-go-v2/service/s3/types"
)

func objectType(key string) string {
	switch {
	case strings.HasPrefix(key, "assets/"):
		return "assets"
	case strings.HasPrefix(key, "project-workspaces/"):
		return "history"
	case strings.Contains(key, "project.json") || strings.HasPrefix(key, "project-json/"):
		return "projectData"
	default:
		return "other"
	}
}

func newClient(endpoint, bucket, accessKey, secretKey, region string, httpClient *http.Client) (*s3.Client, error) {
	parsedEndpoint, err := url.Parse(strings.TrimRight(endpoint, "/"))
	if err != nil || parsedEndpoint.Scheme == "" || parsedEndpoint.Host == "" {
		return nil, errors.New("invalid R2 endpoint")
	}
	if bucket == "" || accessKey == "" || secretKey == "" {
		return nil, errors.New("R2 credentials are incomplete")
	}
	if region == "" {
		region = "auto"
	}
	config := aws.Config{
		Region:      region,
		Credentials: credentials.NewStaticCredentialsProvider(accessKey, secretKey, ""),
		HTTPClient:  httpClient,
	}
	return s3.NewFromConfig(config, func(options *s3.Options) {
		options.BaseEndpoint = aws.String(strings.TrimRight(parsedEndpoint.String(), "/"))
		options.UsePathStyle = true
	}), nil
}

func scan(ctx context.Context, endpoint, bucket, accessKey, secretKey, region string, httpClient *http.Client) map[string]any {
	client, err := newClient(endpoint, bucket, accessKey, secretKey, region, httpClient)
	if err != nil {
		return map[string]any{"ok": false, "error": err.Error()}
	}
	paginator := s3.NewListObjectsV2Paginator(client, &s3.ListObjectsV2Input{Bucket: aws.String(bucket)})
	objects := make(map[string]any)
	pages := 0
	for paginator.HasMorePages() {
		page, err := paginator.NextPage(ctx)
		if err != nil {
			return map[string]any{"ok": false, "error": err.Error()}
		}
		pages++
		for _, item := range page.Contents {
			storedAt := int64(0)
			if item.LastModified != nil {
				storedAt = item.LastModified.UnixMilli()
			}
			key := aws.ToString(item.Key)
			objects[key] = map[string]any{
				"type": objectType(key), "size": aws.ToInt64(item.Size), "storedAt": storedAt,
			}
		}
	}
	return map[string]any{"ok": true, "objects": objects, "pages": pages, "syncedAt": time.Now().UnixMilli()}
}

// ScanJSON lists every object already present in R2 without downloading object
// bodies. The returned inventory is persisted by the OSL layer.
func ScanJSON(endpoint, bucket, accessKey, secretKey, region string) string {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	result := scan(ctx, endpoint, bucket, accessKey, secretKey, region, &http.Client{Timeout: 30 * time.Second})
	encoded, err := json.Marshal(result)
	if err != nil {
		return `{"ok":false,"error":"could not encode R2 inventory"}`
	}
	return string(encoded)
}

const (
	sizeMissing = -1
	sizeUnknown = -2
)

func objectSize(ctx context.Context, endpoint, bucket, accessKey, secretKey, region, key string, httpClient *http.Client) float64 {
	client, err := newClient(endpoint, bucket, accessKey, secretKey, region, httpClient)
	if err != nil {
		return sizeUnknown
	}
	found, err := client.HeadObject(ctx, &s3.HeadObjectInput{Bucket: aws.String(bucket), Key: aws.String(key)})
	var missing *types.NotFound
	if errors.As(err, &missing) {
		return sizeMissing
	}
	if err != nil || found.ContentLength == nil {
		return sizeUnknown
	}
	return float64(*found.ContentLength)
}

func ObjectSize(endpoint, bucket, accessKey, secretKey, region, key string) float64 {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	return objectSize(ctx, endpoint, bucket, accessKey, secretKey, region, key, &http.Client{Timeout: 10 * time.Second})
}
