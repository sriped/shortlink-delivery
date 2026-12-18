package io.github.sriped.shortlink;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.List;
import java.util.Optional;
import java.util.OptionalLong;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Repository;
import org.sqlite.SQLiteConfig;
import org.sqlite.SQLiteDataSource;

@Repository
class ShortLinkRepository {
    // Append one SQL statement per version. SQLite user_version counts applied scripts.
    private static final List<String> SCHEMA_STEPS = List.of(
            "db/001-create-short-links.sql",
            "db/002-redirect-count.sql",
            "db/003-expiration.sql");
    private final SQLiteDataSource database;

    ShortLinkRepository(@Value("${shortlink.database}") String databaseFile) throws SQLException, IOException {
        var settings = new SQLiteConfig();
        settings.setBusyTimeout(5000);
        settings.setTransactionMode(SQLiteConfig.TransactionMode.IMMEDIATE);
        database = new SQLiteDataSource(settings);
        database.setUrl("jdbc:sqlite:" + databaseFile);
        try (Connection session = database.getConnection()) {
            migrate(session);
        }
    }

    private void migrate(Connection session) throws SQLException, IOException {
        // Acquire the write lock before reading the version, even on concurrent startup.
        session.setAutoCommit(false);
        try (var schema = session.createStatement()) {
            int revision;
            try (var result = schema.executeQuery("PRAGMA user_version")) {
                result.next();
                revision = result.getInt(1);
            }
            if (revision < 0 || revision > SCHEMA_STEPS.size()) {
                throw new SQLException("Unsupported database version: " + revision);
            }
            while (revision < SCHEMA_STEPS.size()) {
                var script = new ClassPathResource(SCHEMA_STEPS.get(revision));
                schema.execute(script.getContentAsString(StandardCharsets.UTF_8));
                revision++;
                schema.execute("PRAGMA user_version = " + revision);
            }
            session.commit();
        } catch (SQLException | IOException failure) {
            session.rollback();
            throw failure;
        }
    }

    boolean insertIfAbsent(String alias, String targetUrl) throws SQLException {
        return insertIfAbsent(alias, targetUrl, null);
    }

    boolean insertIfAbsent(String alias, String targetUrl, Long deadlineMillis) throws SQLException {
        String insert = """
                INSERT INTO short_links (alias, target_url, expires_ms)
                VALUES (?, ?, ?) ON CONFLICT(alias) DO NOTHING
                """;
        try (var session = database.getConnection(); var command = session.prepareStatement(insert)) {
            command.setString(1, alias);
            command.setString(2, targetUrl);
            command.setObject(3, deadlineMillis);
            return command.executeUpdate() == 1;
        }
    }

    Optional<String> findTarget(String alias) throws SQLException {
        String sql = "SELECT target_url FROM short_links WHERE alias = ?";
        try (var session = database.getConnection(); var command = session.prepareStatement(sql)) {
            command.setString(1, alias);
            try (var result = command.executeQuery()) {
                return result.next() ? Optional.of(result.getString(1)) : Optional.empty();
            }
        }
    }

    Optional<String> recordRedirect(String alias, long requestedAt) throws SQLException {
        String sql = """
                UPDATE short_links SET clicks = clicks + 1
                WHERE alias = ? AND (expires_ms IS NULL OR expires_ms > ?)
                RETURNING target_url
                """;
        try (var session = database.getConnection(); var command = session.prepareStatement(sql)) {
            command.setString(1, alias);
            command.setLong(2, requestedAt);
            try (var result = command.executeQuery()) {
                return result.next() ? Optional.of(result.getString(1)) : Optional.empty();
            }
        }
    }

    OptionalLong redirectCount(String alias) throws SQLException {
        String sql = "SELECT clicks FROM short_links WHERE alias = ?";
        try (var session = database.getConnection(); var command = session.prepareStatement(sql)) {
            command.setString(1, alias);
            try (var row = command.executeQuery()) {
                return row.next() ? OptionalLong.of(row.getLong(1)) : OptionalLong.empty();
            }
        }
    }
}
