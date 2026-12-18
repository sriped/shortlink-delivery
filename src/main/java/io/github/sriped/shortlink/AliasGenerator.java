package io.github.sriped.shortlink;

import java.security.SecureRandom;
import java.util.Base64;

import org.springframework.stereotype.Component;

@Component
class AliasGenerator {
    private final SecureRandom entropy = new SecureRandom();

    String generate() {
        byte[] seed = new byte[6];
        entropy.nextBytes(seed);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(seed);
    }
}
