package io.github.sriped.shortlink;

import java.time.Clock;

import org.springframework.context.annotation.Bean;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class ShortlinkApplication {
    @Bean
    Clock requestClock() {
        return Clock.systemUTC();
    }

    public static void main(String[] args) {
        SpringApplication.run(ShortlinkApplication.class, args);
    }
}
