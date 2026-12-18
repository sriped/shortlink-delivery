package io.github.sriped.shortlink;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.core.io.ClassPathResource;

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
            assertThat(result.getInt(1)).isEqualTo(2);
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

    @Test
    void upgradesExistingLinksAndPreservesCountsOnReopen(@TempDir Path folder) throws Exception {
        String file = folder.resolve("upgrade.db").toString();
        String jdbc = "jdbc:sqlite:" + file;
        try (var session = DriverManager.getConnection(jdbc); var setup = session.createStatement()) {
            var baseline = new ClassPathResource("db/001-create-short-links.sql");
            setup.execute(baseline.getContentAsString(StandardCharsets.UTF_8));
            setup.execute("INSERT INTO short_links VALUES ('old', 'https://example.org/old')");
            setup.execute("PRAGMA user_version = 1");
        }

        var upgraded = new ShortLinkRepository(file);
        assertThat(upgraded.findTarget("old")).contains("https://example.org/old");
        assertThat(upgraded.insertIfAbsent("new", "https://example.org/new")).isTrue();
        try (var session = DriverManager.getConnection(jdbc); var query = session.createStatement()) {
            try (var rows = query.executeQuery("SELECT COUNT(*) FROM short_links WHERE clicks = 0")) {
                assertThat(rows.next()).isTrue();
                assertThat(rows.getInt(1)).isEqualTo(2);
            }
            assertThatThrownBy(() -> query.executeUpdate("UPDATE short_links SET clicks = -1"))
                    .isInstanceOf(SQLException.class);
            query.executeUpdate("UPDATE short_links SET clicks = 7 WHERE alias = 'old'");
        }

        new ShortLinkRepository(file);
        try (var session = DriverManager.getConnection(jdbc);
             var query = session.createStatement();
             var row = query.executeQuery("SELECT clicks FROM short_links WHERE alias = 'old'")) {
            assertThat(row.next()).isTrue();
            assertThat(row.getLong(1)).isEqualTo(7L);
        }
    }

    @Test
    void concurrentRedirectsCountExactlyOncePerAlias(@TempDir Path folder) throws Exception {
        String file = folder.resolve("counter.db").toString();
        var records = new ShortLinkRepository(file);
        String destination = "https://example.org/shared";
        records.insertIfAbsent("active", destination);
        records.insertIfAbsent("idle", destination);
        assertThat(records.recordRedirect("missing")).isEmpty();
        assertThat(records.findTarget("active")).contains(destination);

        int requests = 32;
        try (var pool = Executors.newFixedThreadPool(8)) {
            var redirects = new ArrayList<Future<String>>();
            for (int index = 0; index < requests; index++) {
                redirects.add(pool.submit(() -> records.recordRedirect("active").orElseThrow()));
            }
            for (var redirect : redirects) {
                assertThat(redirect.get()).isEqualTo(destination);
            }
        }

        try (var session = DriverManager.getConnection("jdbc:sqlite:" + file);
             var query = session.createStatement();
             var rows = query.executeQuery("SELECT alias, clicks FROM short_links ORDER BY alias")) {
            assertThat(rows.next()).isTrue();
            assertThat(rows.getString("alias")).isEqualTo("active");
            assertThat(rows.getLong("clicks")).isEqualTo(requests);
            assertThat(rows.next()).isTrue();
            assertThat(rows.getString("alias")).isEqualTo("idle");
            assertThat(rows.getLong("clicks")).isZero();
            assertThat(rows.next()).isFalse();
        }
    }
}
