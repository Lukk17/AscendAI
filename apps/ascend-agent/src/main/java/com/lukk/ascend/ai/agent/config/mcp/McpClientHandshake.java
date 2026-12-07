package com.lukk.ascend.ai.agent.config.mcp;

import com.lukk.ascend.ai.agent.config.properties.McpStartupProperties;
import io.modelcontextprotocol.client.McpSyncClient;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.locks.ReentrantLock;

/**
 * Runs the MCP {@code initialize} handshake of one client, bounded by {@code app.mcp.startup.init-timeout}.
 *
 * <p>Handshakes of the same connection run one at a time behind one gate, whose generation advances on every
 * success. See ADR-008.
 */
@Component
@ConditionalOnProperty(prefix = "spring.ai.mcp.client", name = "enabled", havingValue = "true", matchIfMissing = true)
public class McpClientHandshake {

    private final McpStartupProperties startupProperties;
    private final Map<String, ClientGate> gates = new ConcurrentHashMap<>();

    public McpClientHandshake(McpStartupProperties startupProperties) {
        this.startupProperties = startupProperties;
    }

    public Duration timeout() {
        return startupProperties.getInitTimeout();
    }

    public long generation(String connectionName) {
        return gateFor(connectionName).generation().get();
    }

    /**
     * Initialises the client while holding its gate.
     *
     * @throws RuntimeException when the server refuses the handshake or does not answer within the init timeout
     */
    public void initialize(McpSyncClient client, String connectionName) {
        ClientGate gate = gateFor(connectionName);
        gate.lock().lock();
        try {
            initializeWithinTimeout(client);
            gate.generation().incrementAndGet();
        } finally {
            gate.lock().unlock();
        }
    }

    /**
     * Initialises the client unless a handshake succeeded after {@code generationSeen} was read.
     *
     * @return false when the handshake was skipped because another caller already reconnected the client
     * @throws RuntimeException when the server refuses the handshake or does not answer within the init timeout
     */
    public boolean initializeUnlessDoneSince(McpSyncClient client, String connectionName, long generationSeen) {
        ClientGate gate = gateFor(connectionName);
        gate.lock().lock();
        try {
            if (gate.generation().get() != generationSeen) {
                return false;
            }

            initializeWithinTimeout(client);
            gate.generation().incrementAndGet();

            return true;
        } finally {
            gate.lock().unlock();
        }
    }

    private void initializeWithinTimeout(McpSyncClient client) {
        Mono.fromRunnable(client::initialize)
                .subscribeOn(Schedulers.boundedElastic())
                .timeout(timeout())
                .block();
    }

    private ClientGate gateFor(String connectionName) {
        return gates.computeIfAbsent(connectionName, key -> new ClientGate());
    }

    private record ClientGate(ReentrantLock lock, AtomicLong generation) {

        private ClientGate() {
            this(new ReentrantLock(), new AtomicLong());
        }
    }
}
