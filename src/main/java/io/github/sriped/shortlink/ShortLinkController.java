package io.github.sriped.shortlink;

import java.net.URI;
import java.security.SecureRandom;
import java.sql.SQLException;
import java.util.Base64;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
class ShortLinkController {
    private final ShortLinkRepository records;
    private final SecureRandom entropy = new SecureRandom();

    ShortLinkController(ShortLinkRepository records) {
        this.records = records;
    }

    record Submission(String url) {}
    record Receipt(String code, String path) {}

    @PostMapping("/links")
    ResponseEntity<Receipt> create(@RequestBody Submission submission) throws SQLException {
        if (submission.url() == null || submission.url().isBlank()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A URL is required");
        }

        byte[] seed = new byte[6];
        entropy.nextBytes(seed);
        String alias = Base64.getUrlEncoder().withoutPadding().encodeToString(seed);
        if (!records.insertIfAbsent(alias, submission.url())) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }

        String path = "/" + alias;
        return ResponseEntity.created(URI.create(path)).body(new Receipt(alias, path));
    }
}
