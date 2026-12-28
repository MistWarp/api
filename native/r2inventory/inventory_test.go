package r2inventory

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestScanListsEveryPageAndClassifiesObjects(t *testing.T) {
	requests := 0
	server := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		requests++
		if request.URL.Path != "/mistwarp" || request.URL.Query().Get("list-type") != "2" {
			t.Fatalf("unexpected request: %s", request.URL.String())
		}
		if request.Header.Get("Authorization") == "" {
			t.Fatal("inventory request was not signed")
		}
		response.Header().Set("Content-Type", "application/xml")
		if request.URL.Query().Get("continuation-token") == "" {
			_, _ = fmt.Fprint(response, `<ListBucketResult><IsTruncated>true</IsTruncated><NextContinuationToken>next page</NextContinuationToken><Contents><Key>assets/a.png</Key><LastModified>2026-08-30T10:00:00Z</LastModified><Size>12</Size></Contents></ListBucketResult>`)
			return
		}
		_, _ = fmt.Fprint(response, `<ListBucketResult><IsTruncated>false</IsTruncated><Contents><Key>project-workspaces/a.mwp</Key><LastModified>2026-08-30T11:00:00Z</LastModified><Size>34</Size></Contents></ListBucketResult>`)
	}))
	defer server.Close()

	result := scan(context.Background(), server.URL, "mistwarp", "access", "secret", "auto", server.Client())
	if result["ok"] != true || result["pages"] != 2 || requests != 2 {
		t.Fatalf("unexpected scan result: %#v", result)
	}
	objects := result["objects"].(map[string]any)
	if objects["assets/a.png"].(map[string]any)["type"] != "assets" {
		t.Fatalf("asset was misclassified: %#v", objects)
	}
	if objects["project-workspaces/a.mwp"].(map[string]any)["type"] != "history" {
		t.Fatalf("history was misclassified: %#v", objects)
	}
	if _, err := json.Marshal(result); err != nil {
		t.Fatal(err)
	}
}

func TestObjectSizeTellsMissingFromUnknown(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		if request.Method != http.MethodHead || request.Header.Get("Authorization") == "" {
			t.Errorf("unexpected request: %s %s", request.Method, request.URL)
		}
		switch request.URL.Path {
		case "/mistwarp/project-json/a.json.gz":
			response.Header().Set("Content-Length", "34")
			response.Header().Set("Content-Encoding", "gzip")
		case "/mistwarp/assets/empty.svg":
			response.Header().Set("Content-Length", "0")
		case "/mistwarp/assets/forbidden.svg":
			response.WriteHeader(http.StatusForbidden)
		default:
			response.WriteHeader(http.StatusNotFound)
		}
	}))
	size := func(key string) float64 {
		return objectSize(context.Background(), server.URL, "mistwarp", "access", "secret", "auto", key, server.Client())
	}
	for key, want := range map[string]float64{
		"project-json/a.json.gz": 34, "assets/empty.svg": 0, "assets/gone.svg": sizeMissing, "assets/forbidden.svg": sizeUnknown,
	} {
		if got := size(key); got != want {
			t.Errorf("%s: got %v, want %v", key, got, want)
		}
	}
	server.Close()
	if got := size("assets/gone.svg"); got != sizeUnknown {
		t.Errorf("no answer: got %v, want %v", got, sizeUnknown)
	}
	if got := ObjectSize("", "mistwarp", "access", "secret", "auto", "assets/gone.svg"); got != sizeUnknown {
		t.Errorf("no endpoint: got %v, want %v", got, sizeUnknown)
	}
}
