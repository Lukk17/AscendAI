package com.lukk.ascend.ai.agent.service.ingestion.client;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lukk.ascend.ai.agent.config.properties.DoclingProperties;
import com.lukk.ascend.ai.agent.exception.IngestionException;
import com.lukk.ascend.ai.agent.service.ingestion.IngestionMetadataKeys;
import com.lukk.ascend.ai.agent.util.NamedByteArrayResource;
import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;
import org.springframework.ai.document.Document;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

@Slf4j
@Component
public class DoclingClient {

    private static final String TYPE_DOCLING = "docling";
    // Docling's /v1/convert/file endpoint binds the multipart field to "files" (plural) -
    // the path segment is "file" (singular), but the form field is "files" because the
    // endpoint supports multi-file batches. Sending "file" returns HTTP 422
    // {"type":"missing","loc":["body","files"],"msg":"Field required"}.
    private static final String PARAM_FILE = "files";
    private static final String PARAM_TO_FORMATS = "to_formats";
    private static final String PARAM_IMAGE_EXPORT_MODE = "image_export_mode";
    private static final String TO_FORMAT_MARKDOWN = "md";
    private static final String IMAGE_EXPORT_PLACEHOLDER = "placeholder";

    private static final String JSON_DOCUMENT = "document";
    private static final String JSON_MD_CONTENT = "md_content";

    private static final String LEGACY_PATH = "/v1/convert";
    private static final String CORRECT_PATH = "/v1/convert/file";

    private final RestClient restClient;
    private final ObjectMapper objectMapper;
    private final DoclingProperties doclingProperties;
    private final String doclingBaseUrl;
    private final String doclingApiPath;

    public DoclingClient(
            @Qualifier("ingestionRestClient") RestClient restClient,
            ObjectMapper objectMapper,
            DoclingProperties doclingProperties,
            @Value("${app.docling.base-url:http://localhost:5001}") String doclingBaseUrl,
            @Value("${app.docling.api-path:/v1/convert/file}") String doclingApiPath) {
        this.restClient = restClient;
        this.objectMapper = objectMapper;
        this.doclingProperties = doclingProperties;
        this.doclingBaseUrl = doclingBaseUrl;
        this.doclingApiPath = normalizePath(doclingApiPath);
    }

    private static String normalizePath(String configured) {
        if (configured == null) {
            return CORRECT_PATH;
        }
        String trimmed = configured.trim();
        if (!trimmed.startsWith("/")) {
            trimmed = "/" + trimmed;
        }
        if (trimmed.length() > 1 && trimmed.endsWith("/")) {
            trimmed = trimmed.substring(0, trimmed.length() - 1);
        }
        if (LEGACY_PATH.equals(trimmed)) {
            log.warn("[DoclingClient] Configured api-path '{}' is the legacy convert endpoint; auto-correcting to '{}'. " +
                    "Update app.docling.api-path in application.yaml to silence this warning.", configured, CORRECT_PATH);
            return CORRECT_PATH;
        }
        return trimmed;
    }

    @PostConstruct
    void logConfiguredEndpoint() {
        log.info("[DoclingClient] Configured upload endpoint: {}{}", doclingBaseUrl, doclingApiPath);
    }

    public List<Document> process(byte[] fileBytes, String filename) {
        log.info("[DoclingClient] Sending file to Docling: {}", filename);

        MultiValueMap<String, Object> body = new LinkedMultiValueMap<>();
        body.add(PARAM_FILE, new NamedByteArrayResource(fileBytes, filename));
        body.add(PARAM_TO_FORMATS, TO_FORMAT_MARKDOWN);
        body.add(PARAM_IMAGE_EXPORT_MODE, IMAGE_EXPORT_PLACEHOLDER);

        String response = postWithRetry(body, filename);
        return parseResponse(response, filename);
    }

    private String postWithRetry(MultiValueMap<String, Object> body, String filename) {
        int maxAttempts = Math.max(1, doclingProperties.getRetryAttempts() + 1);
        RestClientException lastFailure = null;

        for (int attempt = 1; attempt <= maxAttempts; attempt++) {
            try {
                return sendConversionRequest(body);
            } catch (RestClientException e) {
                lastFailure = e;
                if (attempt == maxAttempts || !isTransportFailure(e)) {
                    break;
                }
                log.warn("[DoclingClient] Transient failure calling Docling for page {}, retrying (attempt {}/{}): {}",
                        filename, attempt, maxAttempts, e.getMessage());
                sleepBeforeRetry();
            }
        }
        throw new IngestionException("Failed to process document with Docling: " + filename, lastFailure);
    }

    private boolean isTransportFailure(Throwable exception) {
        Throwable cause = exception.getCause();
        while (cause != null) {
            if (cause instanceof IOException) {
                return true;
            }
            cause = cause.getCause();
        }
        return false;
    }

    private String sendConversionRequest(MultiValueMap<String, Object> body) {
        return restClient.post()
                .uri(doclingBaseUrl + doclingApiPath)
                .contentType(MediaType.MULTIPART_FORM_DATA)
                .body(body)
                .retrieve()
                .body(String.class);
    }

    private void sleepBeforeRetry() {
        try {
            Thread.sleep(doclingProperties.getRetryDelay().toMillis());
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
            throw new IngestionException("Interrupted while retrying Docling call", ie);
        }
    }

    private List<Document> parseResponse(String jsonResponse, String filename) {
        List<Document> documents = new ArrayList<>();
        try {
            JsonNode rootNode = objectMapper.readTree(jsonResponse);
            String extracted = extractMarkdown(rootNode);

            if (extracted.isBlank()) {
                log.warn("[DoclingClient] Empty extraction for {} - response payload top-level keys: {}",
                        filename, rootNode.fieldNames());
            } else {
                log.info("[DoclingClient] Extracted {} characters from {}", extracted.length(), filename);
                documents.add(new Document(extracted, Map.of(
                        IngestionMetadataKeys.SOURCE, filename,
                        IngestionMetadataKeys.TYPE, TYPE_DOCLING)));
            }
        } catch (JsonProcessingException e) {
            throw new IngestionException("Failed to parse Docling JSON response", e);
        }
        return documents;
    }

    private String extractMarkdown(JsonNode rootNode) {
        JsonNode markdown = rootNode.path(JSON_DOCUMENT).path(JSON_MD_CONTENT);

        return markdown.isTextual() ? markdown.asText() : "";
    }
}
