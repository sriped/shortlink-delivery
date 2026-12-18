package io.github.sriped.shortlink;

import java.nio.file.Path;
import java.sql.DriverManager;
import java.sql.SQLException;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ShortLinkRepositoryTest {
    @Test
    void initializesOnceAndPreservesLinksAcrossReopens(@TempDir Path folder) throws Exception {
        String file = folder.resolve("links.db").toString();
        var original = new ShortLinkRepository(file);
        String target = "https://example.org/guide?chapter=2";
        assertThat(original.findTarget("Ab3xK9q2")).isEmpty();
        assertThat(original.insertIfAbsent("Ab3xK9q2", target)).isTrue();

        var reopened = new ShortLinkRepository(file);
        assertThat(reopened.findTarget("Ab3xK9q2")).contains(target);
        try (var session = DriverManager.getConnection("jdbc:sqlite:" + file);
             var query = session.createStatement();
             var result = query.executeQuery("PRAGMA user_version")) {
            assertThat(result.next()).isTrue();
            assertThat(result.getInt(1)).isEqualTo(1);
        }
    }

    @Test
    void duplicateAliasPreservesOriginalTarget(@TempDir Path folder) throws Exception {
        var records = new ShortLinkRepository(folder.resolve("collision.db").toString());
        assertThat(records.insertIfAbsent("same", "https://example.org/first")).isTrue();
        assertThat(records.insertIfAbsent("same", "https://example.org/second")).isFalse();
        assertThat(records.findTarget("same")).contains("https://example.org/first");
    }

    @Test
    void refusesUnknownSchemaVersion(@TempDir Path folder) throws Exception {
        String file = folder.resolve("future.db").toString();
        try (var session = DriverManager.getConnection("jdbc:sqlite:" + file);
             var setup = session.createStatement()) {
            setup.execute("PRAGMA user_version = 999");
        }
        assertThatThrownBy(() -> new ShortLinkRepository(file))
                .isInstanceOf(SQLException.class)
                .hasMessageContaining("Unsupported database version: 999");
    }
}
