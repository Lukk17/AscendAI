package com.lukk.ascend.ai.agent.config.mcp;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.lukk.ascend.ai.agent.config.properties.McpReconnectProperties;
import com.lukk.ascend.ai.agent.config.properties.McpStartupProperties;
import com.lukk.ascend.ai.agent.config.properties.McpToolCacheProperties;
import io.modelcontextprotocol.client.McpSyncClient;
import io.modelcontextprotocol.spec.McpSchema;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.ai.tool.ToolCallback;

import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Function;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class McpReconnectSchedulerTest {

    private static final String WEB_HUNTER = "ascend-web-hunter";
    private static final String WEB_HUNTER_URL = "http://localhost:7021";
    private static final String WEATHER = "ascend-weather-mcp";
    private static final String WEATHER_URL = "http://localhost:9998";

    private McpClientStatusRegistry registry;
    private McpStartupProperties startupProperties;
    private Logger schedulerLogger;
    private ListAppender<ILoggingEvent> logLines;

    @BeforeEach
    void setUp() {
        registry = new McpClientStatusRegistry();
        startupProperties = new McpStartupProperties();
        schedulerLogger = (Logger) LoggerFactory.getLogger(McpReconnectScheduler.class);
        logLines = new ListAppender<>();
        logLines.start();
        schedulerLogger.addAppender(logLines);
        schedulerLogger.setLevel(Level.DEBUG);
    }

    @AfterEach
    void tearDown() {
        schedulerLogger.detachAppender(logLines);
        schedulerLogger.setLevel(null);
    }

    @Test
    @DisplayName("retryFailedClients records a FAILED client that now answers as CONNECTED with its URL and one INFO line")
    void retryFailedClients_FailedClientAnswers_RecordsConnectedWithOneInfoLine() {
        // given
        McpSyncClient webHunter = clientNamed(WEB_HUNTER);
        registry.record(WEB_HUNTER, WEB_HUNTER_URL, McpClientStatus.FAILED);

        // when
        schedulerFor(webHunter).retryFailedClients();

        // then
        verify(webHunter).initialize();
        assertThat(registry.connectedNames()).containsExactly(WEB_HUNTER);
        assertThat(registry.entries()).extracting(McpClientEntry::url).containsExactly(WEB_HUNTER_URL);
        assertThat(logLines.list).singleElement().satisfies(line -> {
            assertThat(line.getLevel()).isEqualTo(Level.INFO);
            assertThat(line.getFormattedMessage()).contains(WEB_HUNTER);
        });
    }

    @Test
    @DisplayName("retryFailedClients leaves a client that is still down FAILED and writes at most one DEBUG line")
    void retryFailedClients_FailedClientStillDown_StaysFailedWithAtMostOneDebugLine() {
        // given
        McpSyncClient webHunter = clientNamed(WEB_HUNTER);
        doThrow(new IllegalStateException("Connection refused")).when(webHunter).initialize();
        registry.record(WEB_HUNTER, WEB_HUNTER_URL, McpClientStatus.FAILED);

        // when
        schedulerFor(webHunter).retryFailedClients();

        // then
        assertThat(registry.connectedNames()).isEmpty();
        assertThat(registry.failedNames()).containsExactly(WEB_HUNTER);
        assertThat(logLines.list).hasSizeLessThanOrEqualTo(1)
                .allSatisfy(line -> assertThat(line.getLevel()).isEqualTo(Level.DEBUG));
    }

    @Test
    @DisplayName("retryFailedClients never contacts a client that is already CONNECTED")
    void retryFailedClients_ConnectedClient_IsNeverContacted() {
        // given
        McpSyncClient weather = clientNamed(WEATHER);
        registry.record(WEATHER, WEATHER_URL, McpClientStatus.CONNECTED);

        // when
        schedulerFor(weather).retryFailedClients();

        // then
        verify(weather, never()).initialize();
    }

    @Test
    @DisplayName("retryFailedClients never contacts a client that has no registry entry")
    void retryFailedClients_ClientWithoutRegistryEntry_IsNeverContacted() {
        // given
        McpSyncClient unrecorded = clientNamed(WEB_HUNTER);

        // when
        schedulerFor(unrecorded).retryFailedClients();

        // then
        verify(unrecorded, never()).initialize();
        assertThat(registry.entries()).isEmpty();
    }

    @Test
    @DisplayName("retryFailedClients gives up on a stalled server within the init timeout")
    void retryFailedClients_HandshakeStalls_EndsWithinInitTimeout() {
        // given
        startupProperties.setInitTimeout(Duration.ofMillis(100));
        McpSyncClient stalling = clientNamed(WEB_HUNTER);
        doAnswer(invocation -> {
            TimeUnit.SECONDS.sleep(5);

            return null;
        }).when(stalling).initialize();
        registry.record(WEB_HUNTER, WEB_HUNTER_URL, McpClientStatus.FAILED);

        // when
        long startedAt = System.nanoTime();
        schedulerFor(stalling).retryFailedClients();
        Duration elapsed = Duration.ofNanos(System.nanoTime() - startedAt);

        // then
        assertThat(elapsed).isLessThan(Duration.ofSeconds(1));
        assertThat(registry.failedNames()).containsExactly(WEB_HUNTER);
    }

    @Test
    @DisplayName("retryFailedClients keeps every exception inside and still retries the other FAILED clients")
    void retryFailedClients_OneClientThrowsWhileNamed_NoExceptionLeavesAndOthersRetried() {
        // given
        McpSyncClient broken = mock(McpSyncClient.class);
        when(broken.getClientInfo()).thenThrow(new IllegalStateException("client closed"));
        McpSyncClient webHunter = clientNamed(WEB_HUNTER);
        registry.record(WEB_HUNTER, WEB_HUNTER_URL, McpClientStatus.FAILED);
        McpReconnectScheduler scheduler = schedulerFor(broken, webHunter);

        // then
        assertThatCode(scheduler::retryFailedClients).doesNotThrowAnyException();
        assertThat(registry.connectedNames()).containsExactly(WEB_HUNTER);
    }

    @Test
    @DisplayName("a reconnected client invalidates the cached tool listing so the next request lists its server")
    void retryFailedClients_ClientReconnected_NextListingIncludesItsServer() {
        // given
        McpSyncClient webHunter = clientNamed(WEB_HUNTER);
        registry.record(WEATHER, WEATHER_URL, McpClientStatus.CONNECTED);
        registry.record(WEB_HUNTER, WEB_HUNTER_URL, McpClientStatus.FAILED);
        McpToolCallbackCache cache = new McpToolCallbackCache(registry, new McpToolCacheProperties(), Clock.systemUTC());
        AtomicInteger listings = new AtomicInteger();
        Function<Set<String>, ToolCallback[]> lister = connected -> {
            listings.incrementAndGet();

            return new ToolCallback[0];
        };
        cache.getOrList(lister);

        // when
        schedulerFor(webHunter).retryFailedClients();
        cache.getOrList(lister);

        // then
        assertThat(listings).hasValue(2);
    }

    private McpReconnectScheduler schedulerFor(McpSyncClient... clients) {
        return new McpReconnectScheduler(List.of(clients), registry, new McpClientHandshake(startupProperties),
                new McpReconnectProperties(Duration.ofSeconds(60)));
    }

    private static McpSyncClient clientNamed(String connectionName) {
        McpSyncClient client = mock(McpSyncClient.class);
        when(client.getClientInfo()).thenReturn(
                new McpSchema.Implementation("AscendAI-Agent - " + connectionName, connectionName, "0.0.1"));

        return client;
    }
}
