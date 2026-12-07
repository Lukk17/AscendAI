package com.lukk.ascend.ai.agent.config.mcp;

import com.lukk.ascend.ai.agent.config.properties.McpReconnectProperties;
import io.modelcontextprotocol.client.McpSyncClient;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.SchedulingConfigurer;
import org.springframework.scheduling.config.FixedDelayTask;
import org.springframework.scheduling.config.ScheduledTaskRegistrar;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.List;
import java.util.Set;

/**
 * Retries every MCP client the {@link McpClientStatusRegistry} reports as {@link McpClientStatus#FAILED},
 * once per {@code app.mcp.reconnect.interval}, on Spring Boot's task scheduler. See ADR-008.
 */
@Component
@ConditionalOnProperty(prefix = "spring.ai.mcp.client", name = "enabled", havingValue = "true", matchIfMissing = true)
@Slf4j
public class McpReconnectScheduler implements SchedulingConfigurer {

    private final List<McpSyncClient> mcpSyncClients;
    private final McpClientStatusRegistry registry;
    private final McpClientHandshake handshake;
    private final McpReconnectProperties reconnectProperties;

    public McpReconnectScheduler(List<McpSyncClient> mcpSyncClients,
                                 McpClientStatusRegistry registry,
                                 McpClientHandshake handshake,
                                 McpReconnectProperties reconnectProperties) {
        this.mcpSyncClients = mcpSyncClients;
        this.registry = registry;
        this.handshake = handshake;
        this.reconnectProperties = reconnectProperties;
    }

    @Override
    public void configureTasks(ScheduledTaskRegistrar taskRegistrar) {
        Duration interval = reconnectProperties.interval();
        taskRegistrar.addFixedDelayTask(new FixedDelayTask(this::retryFailedClients, interval, interval));
    }

    void retryFailedClients() {
        Set<String> failedNames = registry.failedNames();
        if (failedNames.isEmpty()) {
            return;
        }

        for (McpSyncClient client : mcpSyncClients) {
            retryIfFailed(client, failedNames);
        }
    }

    private void retryIfFailed(McpSyncClient client, Set<String> failedNames) {
        String connectionName = McpConnectionNames.fallbackName(client);
        try {
            connectionName = McpConnectionNames.resolve(client);
            if (!failedNames.contains(connectionName)) {
                return;
            }

            handshake.initialize(client, connectionName);
            registry.markConnected(connectionName);
            log.info("MCP client '{}' reconnected in the background, its tools are offered again", connectionName);
        } catch (RuntimeException e) {
            log.debug("MCP client '{}' still unreachable, next attempt in {}: {}",
                    connectionName, reconnectProperties.interval(), e.getMessage());
        }
    }
}
