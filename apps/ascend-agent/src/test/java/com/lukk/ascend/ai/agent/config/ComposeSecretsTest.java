package com.lukk.ascend.ai.agent.config;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.config.YamlPropertiesFactoryBean;
import org.springframework.core.io.FileSystemResource;

import java.nio.file.Path;
import java.util.List;
import java.util.Objects;
import java.util.Properties;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.assertThat;

class ComposeSecretsTest {

    private static final Path REPOSITORY = Path.of("..", "..");
    private static final Properties COMPOSE = readCompose();

    @ParameterizedTest
    @CsvSource({
            "ascend-agent, OPENAI_API_KEY, openai_api_key, OPENAI_API_KEY",
            "ascend-agent, ASCEND_ANTHROPIC_API_KEY, ascend_anthropic_api_key, ASCEND_ANTHROPIC_API_KEY",
            "ascend-agent, GEMINI_API_KEY, gemini_api_key, GEMINI_API_KEY",
            "ascend-agent, MINIMAX_API_KEY, minimax_api_key, MINIMAX_API_KEY",
            "postgres-exporter, DATA_SOURCE_PASS, data_source_pass, data_source_pass",
            "redis-exporter, REDIS_EXPORTER_PASSWORDS, redis_exporter_passwords, redis_exporter_passwords"
    })
    @DisplayName("A container gets each secret as a file and never as a variable")
    void secret_ReachesTheContainer_AsAFileOnly(String service, String variable, String secret, String file) {
        // when
        List<String> variables = list("services." + service + ".environment", "");
        List<String> sources = list("services." + service + ".secrets", ".source");
        List<String> targets = list("services." + service + ".secrets", ".target");

        // then
        assertThat(variables).noneMatch(line -> line.startsWith(variable + "="));
        assertThat(targets).contains(file);
        assertThat(sources.get(targets.indexOf(file))).isEqualTo(secret + "${" + variable + ":+_from_env}");
        assertThat(COMPOSE.getProperty("secrets." + secret + "_from_env.environment")).isEqualTo(variable);
        assertThat(REPOSITORY.resolve(COMPOSE.getProperty("secrets." + secret + ".file"))).isRegularFile();
    }

    @Test
    @DisplayName("The agent container mounts no secret file whose name is a property name with a dot")
    void agentSecretFiles_Names_HoldNoDot() {
        // when
        List<String> targets = list("services.ascend-agent.secrets", ".target");

        // then
        assertThat(targets).isNotEmpty().allMatch(target -> target.matches("[A-Z0-9_]+"));
    }

    @Test
    @DisplayName("The Postgres exporter reads its password from the secret file")
    void postgresExporter_Password_ComesFromTheSecretFile() {
        // when
        List<String> variables = list("services.postgres-exporter.environment", "");

        // then
        assertThat(variables).contains("DATA_SOURCE_PASS_FILE=/run/secrets/data_source_pass");
    }

    @Test
    @DisplayName("The Redis exporter reads its passwords from the secret file, and no file while none are set")
    void redisExporter_Passwords_ComeFromTheSecretFile() {
        // when
        List<String> variables = list("services.redis-exporter.environment", "");

        // then
        assertThat(variables).contains(
                "REDIS_PASSWORD_FILE=${REDIS_EXPORTER_PASSWORDS:+/run/secrets/redis_exporter_passwords}");
    }

    private static List<String> list(String key, String suffix) {
        return IntStream.iterate(0, index -> index + 1)
                .mapToObj(index -> COMPOSE.getProperty(key + "[" + index + "]" + suffix))
                .takeWhile(Objects::nonNull)
                .toList();
    }

    private static Properties readCompose() {
        YamlPropertiesFactoryBean yaml = new YamlPropertiesFactoryBean();
        yaml.setResources(new FileSystemResource(REPOSITORY.resolve("compose.yaml")));

        return Objects.requireNonNull(yaml.getObject());
    }
}
