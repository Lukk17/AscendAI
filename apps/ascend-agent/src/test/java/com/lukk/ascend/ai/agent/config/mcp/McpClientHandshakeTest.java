package com.lukk.ascend.ai.agent.config.mcp;

import com.lukk.ascend.ai.agent.config.properties.McpStartupProperties;
import io.modelcontextprotocol.client.McpSyncClient;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

class McpClientHandshakeTest {

    private static final String WEB_HUNTER = "ascend-web-hunter";

    private McpStartupProperties startupProperties;
    private McpClientHandshake handshake;

    @BeforeEach
    void setUp() {
        startupProperties = new McpStartupProperties();
        handshake = new McpClientHandshake(startupProperties);
    }

    @Test
    @DisplayName("initialize advances the generation of the connection after a successful handshake")
    void initialize_HandshakeSucceeds_AdvancesGeneration() {
        // given
        McpSyncClient client = mock(McpSyncClient.class);
        long before = handshake.generation(WEB_HUNTER);

        // when
        handshake.initialize(client, WEB_HUNTER);

        // then
        verify(client).initialize();
        assertThat(handshake.generation(WEB_HUNTER)).isEqualTo(before + 1);
    }

    @Test
    @DisplayName("initialize rethrows a refused handshake and leaves the generation unchanged")
    void initialize_HandshakeRefused_ThrowsAndKeepsGeneration() {
        // given
        McpSyncClient client = mock(McpSyncClient.class);
        doThrow(new IllegalStateException("Connection refused")).when(client).initialize();
        long before = handshake.generation(WEB_HUNTER);

        // then
        assertThatThrownBy(() -> handshake.initialize(client, WEB_HUNTER)).isInstanceOf(RuntimeException.class);
        assertThat(handshake.generation(WEB_HUNTER)).isEqualTo(before);
    }

    @Test
    @DisplayName("initialize gives up within the init timeout when the handshake stalls")
    void initialize_HandshakeStalls_ThrowsWithinInitTimeout() {
        // given
        startupProperties.setInitTimeout(Duration.ofMillis(100));
        McpSyncClient client = mock(McpSyncClient.class);
        doAnswer(invocation -> {
            TimeUnit.SECONDS.sleep(5);

            return null;
        }).when(client).initialize();

        // when
        long startedAt = System.nanoTime();
        assertThatThrownBy(() -> handshake.initialize(client, WEB_HUNTER)).isInstanceOf(RuntimeException.class);
        Duration elapsed = Duration.ofNanos(System.nanoTime() - startedAt);

        // then
        assertThat(elapsed).isLessThan(Duration.ofSeconds(1));
    }

    @Test
    @DisplayName("initializeUnlessDoneSince skips the handshake when another caller already reconnected the client")
    void initializeUnlessDoneSince_GenerationMoved_SkipsHandshake() {
        // given
        McpSyncClient client = mock(McpSyncClient.class);
        long seen = handshake.generation(WEB_HUNTER);
        handshake.initialize(mock(McpSyncClient.class), WEB_HUNTER);

        // when
        boolean handshakeRan = handshake.initializeUnlessDoneSince(client, WEB_HUNTER, seen);

        // then
        assertThat(handshakeRan).isFalse();
        verify(client, never()).initialize();
    }

    @Test
    @DisplayName("a background retry and a stale-session reconnect of the same client handshake one at a time")
    void initialize_ConcurrentWithStaleSessionReconnect_HandshakesOneAtATime() throws Exception {
        // given
        McpSyncClient client = mock(McpSyncClient.class);
        AtomicInteger running = new AtomicInteger();
        AtomicInteger mostRunningAtOnce = new AtomicInteger();
        AtomicInteger handshakes = new AtomicInteger();
        doAnswer(invocation -> {
            mostRunningAtOnce.accumulateAndGet(running.incrementAndGet(), Math::max);
            handshakes.incrementAndGet();
            TimeUnit.MILLISECONDS.sleep(200);
            running.decrementAndGet();

            return null;
        }).when(client).initialize();
        long seenBeforeDiscovery = handshake.generation(WEB_HUNTER);
        CountDownLatch startLine = new CountDownLatch(1);

        // when
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            Future<?> backgroundRetry = pool.submit(() -> {
                startLine.await();
                handshake.initialize(client, WEB_HUNTER);

                return null;
            });
            Future<Boolean> staleSessionReconnect = pool.submit(() -> {
                startLine.await();
                TimeUnit.MILLISECONDS.sleep(50);

                return handshake.initializeUnlessDoneSince(client, WEB_HUNTER, seenBeforeDiscovery);
            });
            startLine.countDown();
            backgroundRetry.get(10, TimeUnit.SECONDS);
            staleSessionReconnect.get(10, TimeUnit.SECONDS);
        } finally {
            pool.shutdownNow();
        }

        // then
        assertThat(mostRunningAtOnce).hasValue(1);
        assertThat(handshakes).hasValue(1);
    }
}
