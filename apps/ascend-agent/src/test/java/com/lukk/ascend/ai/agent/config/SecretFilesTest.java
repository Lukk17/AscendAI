package com.lukk.ascend.ai.agent.config;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.boot.WebApplicationType;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.ConfigurableEnvironment;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.env.SystemEnvironmentPropertySource;
import org.springframework.core.io.ClassPathResource;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class SecretFilesTest {

    private static final String CONTAINER_SETTINGS = "application-docker.yaml";
    private static final String CONTAINER_SECRETS_FOLDER = "/run/secrets/";
    private static final String OPENAI_KEY = "app.ai.providers.openai.api-key";
    private static final String GEMINI_KEY = "app.ai.providers.gemini.api-key";
    private static final String NOT_SET = "not-set";

    @TempDir
    private Path settingsFolder;

    @TempDir
    private Path secretsFolder;

    @BeforeEach
    void readSecretsFromTheTemporaryFolder() throws IOException {
        String settings = new ClassPathResource(CONTAINER_SETTINGS).getContentAsString(StandardCharsets.UTF_8);

        Files.writeString(settingsFolder.resolve(CONTAINER_SETTINGS),
                settings.replace(CONTAINER_SECRETS_FOLDER, secretsFolder + "/"));
    }

    @ParameterizedTest
    @CsvSource({
            "OPENAI_API_KEY, app.ai.providers.openai.api-key",
            "OPENAI_API_KEY, app.embedding.providers.openai.api-key",
            "GEMINI_API_KEY, app.ai.providers.gemini.api-key",
            "GEMINI_API_KEY, app.embedding.providers.gemini.api-key",
            "ASCEND_ANTHROPIC_API_KEY, app.ai.providers.anthropic.api-key",
            "MINIMAX_API_KEY, app.ai.providers.minimax.api-key"
    })
    @DisplayName("A container reads each provider key from the secret file named after its variable, without the final line feed")
    void dockerProfile_SecretFilePresent_ReadsTheKeyFromIt(String secret, String property) throws IOException {
        // given
        writeSecret(secret, "key-from-file\n");

        // when
        String key = readSetting(property, Map.of());

        // then
        assertThat(key).isEqualTo("key-from-file");
    }

    @Test
    @DisplayName("A variable wins over the secret file of the same name")
    void dockerProfile_VariableAndFilePresent_ReadsTheVariable() throws IOException {
        // given
        writeSecret("OPENAI_API_KEY", "key-from-file");
        writeSecret("GEMINI_API_KEY", "key-from-file");
        Map<String, Object> variables = Map.of("OPENAI_API_KEY", "key-from-variable");

        // when
        String openAiKey = readSetting(OPENAI_KEY, variables);
        String geminiKey = readSetting(GEMINI_KEY, variables);

        // then
        assertThat(openAiKey).isEqualTo("key-from-variable");
        assertThat(geminiKey).isEqualTo("key-from-file");
    }

    @Test
    @DisplayName("An empty secret file gives the same empty key as an empty variable")
    void dockerProfile_EmptySecretFile_ReadsAnEmptyKey() throws IOException {
        // given
        writeSecret("OPENAI_API_KEY", "");

        // when
        String keyOfEmptyFile = readSetting(OPENAI_KEY, Map.of());
        String keyOfEmptyVariable = readSetting(GEMINI_KEY, Map.of("GEMINI_API_KEY", ""));

        // then
        assertThat(keyOfEmptyFile).isEmpty();
        assertThat(keyOfEmptyFile).isEqualTo(keyOfEmptyVariable);
    }

    @Test
    @DisplayName("Without the secrets folder a container reads the variable, and the default when it is unset")
    void dockerProfile_NoSecretsFolder_ReadsTheVariable() throws IOException {
        // given
        Files.delete(secretsFolder);
        Map<String, Object> variables = Map.of("OPENAI_API_KEY", "key-from-variable");

        // when
        String openAiKey = readSetting(OPENAI_KEY, variables);
        String geminiKey = readSetting(GEMINI_KEY, variables);

        // then
        assertThat(openAiKey).isEqualTo("key-from-variable");
        assertThat(geminiKey).isEqualTo(NOT_SET);
    }

    @ParameterizedTest
    @CsvSource({
            "SPRING_DATASOURCE_PASSWORD, spring.datasource.password",
            "APP_S3_SECRET_KEY, app.s3.secret-key",
            "SERVER_PORT, server.port"
    })
    @DisplayName("A secret file named in the style of a variable sets no property of another name")
    void dockerProfile_FileNamedLikeABoundVariable_LeavesThePropertyAlone(String file, String property)
            throws IOException {
        // given
        String settingWithoutFile = readSetting(property, Map.of());
        writeSecret(file, "value-from-file");

        // when
        String setting = readSetting(property, Map.of());
        String fileValue = readSetting(file, Map.of());

        // then
        assertThat(setting).isEqualTo(settingWithoutFile);
        assertThat(fileValue).isEqualTo("value-from-file");
    }

    private void writeSecret(String name, String value) throws IOException {
        Files.writeString(secretsFolder.resolve(name), value);
    }

    private String readSetting(String property, Map<String, Object> variables) {
        try (ConfigurableApplicationContext context = new SpringApplicationBuilder(EmptyConfiguration.class)
                .web(WebApplicationType.NONE)
                .profiles("docker")
                .run("--spring.config.additional-location=file:" + settingsFolder + "/")) {
            ConfigurableEnvironment environment = context.getEnvironment();
            String systemEnvironment = StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME;
            environment.getPropertySources().replace(
                    systemEnvironment, new SystemEnvironmentPropertySource(systemEnvironment, variables));

            return environment.getProperty(property);
        }
    }

    @Configuration(proxyBeanMethods = false)
    static class EmptyConfiguration {
    }
}
