package com.lukk.ascend.ai.agent.config.mcp;

import com.lukk.ascend.ai.agent.config.SchedulingConfig;
import com.lukk.ascend.ai.agent.config.properties.McpReconnectProperties;
import com.lukk.ascend.ai.agent.config.properties.McpStartupProperties;
import io.modelcontextprotocol.client.McpSyncClient;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.boot.autoconfigure.AutoConfigurations;
import org.springframework.boot.autoconfigure.task.TaskSchedulingAutoConfiguration;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.config.FixedDelayTask;
import org.springframework.scheduling.config.ScheduledTask;
import org.springframework.scheduling.config.ScheduledTaskHolder;

import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;

class McpReconnectSchedulingTest {

    private final ApplicationContextRunner contextRunner = new ApplicationContextRunner()
            .withConfiguration(AutoConfigurations.of(TaskSchedulingAutoConfiguration.class))
            .withUserConfiguration(SchedulingConfig.class, ReconnectWiring.class)
            .withPropertyValues("app.mcp.reconnect.interval=7s");

    @Test
    @DisplayName("the retry runs on Spring Boot's own task scheduler with a fixed delay of the configured interval")
    void context_ReconnectSchedulerRegistered_RunsOnBootSchedulerAtConfiguredInterval() {
        contextRunner.run(context -> {
            // then
            assertThat(context.getBeansOfType(TaskScheduler.class)).containsOnlyKeys("taskScheduler");
            assertThat(context.getBean(ScheduledTaskHolder.class).getScheduledTasks())
                    .extracting(ScheduledTask::getTask)
                    .singleElement()
                    .isInstanceOfSatisfying(FixedDelayTask.class, task -> {
                        assertThat(task.getIntervalDuration()).isEqualTo(Duration.ofSeconds(7));
                        assertThat(task.getInitialDelayDuration()).isEqualTo(Duration.ofSeconds(7));
                    });
        });
    }

    @Configuration(proxyBeanMethods = false)
    @EnableConfigurationProperties(McpReconnectProperties.class)
    @Import(McpReconnectScheduler.class)
    static class ReconnectWiring {

        @Bean
        McpSyncClient webHunterClient() {
            return mock(McpSyncClient.class);
        }

        @Bean
        McpClientStatusRegistry mcpClientStatusRegistry() {
            return new McpClientStatusRegistry();
        }

        @Bean
        McpClientHandshake mcpClientHandshake() {
            return new McpClientHandshake(new McpStartupProperties());
        }
    }
}
