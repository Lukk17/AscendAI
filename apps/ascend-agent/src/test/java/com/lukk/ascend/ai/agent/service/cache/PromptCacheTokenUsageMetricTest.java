package com.lukk.ascend.ai.agent.service.cache;

import com.lukk.ascend.ai.agent.config.properties.PromptCacheProperties;
import io.micrometer.core.instrument.Counter;
import io.micrometer.observation.ObservationRegistry;
import io.micrometer.prometheusmetrics.PrometheusConfig;
import io.micrometer.prometheusmetrics.PrometheusMeterRegistry;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.ai.anthropic.api.AnthropicApi;
import org.springframework.ai.chat.messages.AssistantMessage;
import org.springframework.ai.chat.metadata.ChatResponseMetadata;
import org.springframework.ai.chat.metadata.DefaultUsage;
import org.springframework.ai.chat.model.ChatResponse;
import org.springframework.ai.chat.model.Generation;
import org.springframework.ai.chat.observation.ChatModelMeterObservationHandler;
import org.springframework.ai.chat.observation.ChatModelObservationContext;
import org.springframework.ai.chat.observation.ChatModelObservationDocumentation;
import org.springframework.ai.chat.observation.DefaultChatModelObservationConvention;
import org.springframework.ai.chat.prompt.ChatOptions;
import org.springframework.ai.chat.prompt.Prompt;
import org.springframework.ai.openai.api.OpenAiApi;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

class PromptCacheTokenUsageMetricTest {

    private static final String TOKEN_USAGE = "gen_ai.client.token.usage";
    private static final String MODEL = "model-a";
    private static final int PROMPT_TOKENS = 1024;
    private static final int COMPLETION_TOKENS = 100;
    private static final int TOTAL_TOKENS = PROMPT_TOKENS + COMPLETION_TOKENS;

    private final PrometheusMeterRegistry meterRegistry = new PrometheusMeterRegistry(PrometheusConfig.DEFAULT);
    private final List<String> registrationFailures = new ArrayList<>();

    @BeforeEach
    void setUp() {
        meterRegistry.config().onMeterRegistrationFailed(
                (id, reason) -> registrationFailures.add(id.getName() + ": " + reason));
    }

    static Stream<Arguments> providersWithNativeUsage() {
        return Stream.of(
                Arguments.of("anthropic", new AnthropicApi.Usage(PROMPT_TOKENS, COMPLETION_TOKENS, 0, 256)),
                Arguments.of("gemini", new OpenAiApi.Usage(COMPLETION_TOKENS, PROMPT_TOKENS, TOTAL_TOKENS,
                        new OpenAiApi.Usage.PromptTokensDetails(0, 512), null)),
                Arguments.of("lmstudio", null));
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("providersWithNativeUsage")
    @DisplayName("recordOutcome after an observed chat call registers no second token usage meter and counts each token once")
    void recordOutcome_AfterObservedChatCall_CountsTokenUsageOnceWithoutRegistrationFailure(String provider,
                                                                                         Object nativeUsage) {
        // given
        ChatResponse response = responseWith(new DefaultUsage(PROMPT_TOKENS, COMPLETION_TOKENS, TOTAL_TOKENS, nativeUsage));
        observeChatCall(provider, response);
        PromptCacheStrategy strategy = resolverWithEveryCacheEnabled().resolve(provider);

        // when
        strategy.recordOutcome("user", response);

        // then
        assertThat(registrationFailures).isEmpty();
        assertThat(meterRegistry.find(TOKEN_USAGE).tag("gen_ai.token.type", "input").counters())
                .singleElement()
                .extracting(Counter::count)
                .isEqualTo((double) PROMPT_TOKENS);
    }

    private void observeChatCall(String provider, ChatResponse response) {
        ObservationRegistry observationRegistry = ObservationRegistry.create();
        observationRegistry.observationConfig().observationHandler(new ChatModelMeterObservationHandler(meterRegistry));
        ChatModelObservationContext context = ChatModelObservationContext.builder()
                .prompt(new Prompt("hello", ChatOptions.builder().model(MODEL).build()))
                .provider(provider)
                .build();

        ChatModelObservationDocumentation.CHAT_MODEL_OPERATION
                .observation(null, new DefaultChatModelObservationConvention(), () -> context, observationRegistry)
                .observe(() -> context.setResponse(response));
    }

    private PromptCacheStrategyResolver resolverWithEveryCacheEnabled() {
        PromptCacheProperties properties = new PromptCacheProperties();
        properties.setEnabled(true);
        PromptCacheProperties.ProviderCache enabled = new PromptCacheProperties.ProviderCache();
        enabled.setEnabled(true);
        properties.setProviders(Map.of("anthropic", enabled, "gemini", enabled, "lmstudio", enabled));
        PromptCacheStrategyResolver resolver = new PromptCacheStrategyResolver(properties, meterRegistry);
        resolver.init();

        return resolver;
    }

    private static ChatResponse responseWith(DefaultUsage usage) {
        return new ChatResponse(List.of(new Generation(new AssistantMessage("hi"))),
                ChatResponseMetadata.builder().usage(usage).model(MODEL).build());
    }
}
