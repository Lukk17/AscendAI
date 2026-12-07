package com.lukk.ascend.ai.agent.config.properties;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.context.properties.source.MapConfigurationPropertySource;

import java.time.Duration;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class McpReconnectPropertiesTest {

    private static final String PREFIX = "app.mcp.reconnect";

    @Test
    @DisplayName("interval defaults to 60 seconds when nothing is configured")
    void bind_NothingConfigured_IntervalIsSixtySeconds() {
        // when
        McpReconnectProperties properties = bind(Map.of());

        // then
        assertThat(properties.interval()).isEqualTo(Duration.ofSeconds(60));
    }

    @Test
    @DisplayName("interval binds a configured duration")
    void bind_IntervalConfigured_IntervalIsTheConfiguredDuration() {
        // when
        McpReconnectProperties properties = bind(Map.of(PREFIX + ".interval", "15s"));

        // then
        assertThat(properties.interval()).isEqualTo(Duration.ofSeconds(15));
    }

    private static McpReconnectProperties bind(Map<String, String> values) {
        return new Binder(new MapConfigurationPropertySource(values))
                .bindOrCreate(PREFIX, McpReconnectProperties.class);
    }
}
