package com.lukk.ascend.ai.agent.service.provider;

import io.micrometer.common.KeyValue;
import org.springframework.ai.chat.observation.ChatModelObservationContext;
import org.springframework.ai.chat.observation.ChatModelObservationDocumentation.LowCardinalityKeyNames;
import org.springframework.ai.chat.observation.DefaultChatModelObservationConvention;

/**
 * Reports the configured provider name, such as {@code gemini}, as {@code gen_ai.system} in place of the API
 * family Spring AI reports.
 */
public class ProviderChatModelObservationConvention extends DefaultChatModelObservationConvention {

    private final String providerName;

    public ProviderChatModelObservationConvention(String providerName) {
        this.providerName = providerName;
    }

    @Override
    protected KeyValue aiProvider(ChatModelObservationContext context) {
        return KeyValue.of(LowCardinalityKeyNames.AI_PROVIDER, providerName);
    }
}
