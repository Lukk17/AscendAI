package com.lukk.ascend.ai.agent.service.provider;

import com.lukk.ascend.ai.agent.config.properties.AiProviderProperties;
import com.lukk.ascend.ai.agent.config.properties.AiProviderProperties.ProviderConfig;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import io.micrometer.observation.ObservationRegistry;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.ai.chat.observation.ChatModelMeterObservationHandler;
import org.springframework.ai.chat.prompt.Prompt;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class ChatModelResolverTokenUsageMetricTest {

    private static final String PROVIDER_GEMINI = "gemini";
    private static final String MODEL = "gemini-flash-latest";
    private static final String COMPLETION_BODY = """
            {"id":"c1","object":"chat.completion","created":1,"model":"gemini-flash-latest",
             "choices":[{"index":0,"message":{"role":"assistant","content":"hi"},"finish_reason":"stop"}],
             "usage":{"prompt_tokens":7,"completion_tokens":3,"total_tokens":10}}
            """;

    private HttpServer openAiCompatibleServer;

    @BeforeEach
    void startOpenAiCompatibleServer() throws IOException {
        openAiCompatibleServer = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        openAiCompatibleServer.createContext("/v1/chat/completions", ChatModelResolverTokenUsageMetricTest::answerCompletion);
        openAiCompatibleServer.start();
    }

    @AfterEach
    void stopOpenAiCompatibleServer() {
        openAiCompatibleServer.stop(0);
    }

    @Test
    @DisplayName("a chat call through an OpenAI-compatible provider counts its tokens under the configured provider name")
    void call_OpenAiCompatibleProvider_CountsTokenUsageUnderConfiguredProviderName() {
        // given
        SimpleMeterRegistry meterRegistry = new SimpleMeterRegistry();
        ObservationRegistry observationRegistry = ObservationRegistry.create();
        observationRegistry.observationConfig().observationHandler(new ChatModelMeterObservationHandler(meterRegistry));
        ChatModelResolver resolver = new ChatModelResolver(propertiesFor(PROVIDER_GEMINI), new ToolCallTracker(),
                observationRegistry);
        resolver.initializeProviders();

        // when
        resolver.resolve(PROVIDER_GEMINI).call(new Prompt("hello"));

        // then
        Counter input = meterRegistry.find("gen_ai.client.token.usage")
                .tag("gen_ai.system", PROVIDER_GEMINI)
                .tag("gen_ai.token.type", "input")
                .counter();
        assertThat(input).isNotNull();
        assertThat(input.count()).isEqualTo(7.0);
    }

    private AiProviderProperties propertiesFor(String providerName) {
        ProviderConfig config = new ProviderConfig();
        config.setEnabled(true);
        config.setType("openai");
        config.setBaseUrl("http://127.0.0.1:" + openAiCompatibleServer.getAddress().getPort());
        config.setApiKey("test-key");
        config.setModel(MODEL);

        AiProviderProperties properties = new AiProviderProperties();
        properties.setDefaultProvider(providerName);
        properties.setProviders(Map.of(providerName, config));

        return properties;
    }

    private static void answerCompletion(HttpExchange exchange) throws IOException {
        exchange.getRequestBody().readAllBytes();
        byte[] body = COMPLETION_BODY.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.sendResponseHeaders(200, body.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(body);
        }
    }
}
