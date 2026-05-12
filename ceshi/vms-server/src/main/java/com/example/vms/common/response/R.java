package com.example.vms.common.response;

import lombok.Data;

@Data
public class R<T> {
    private int code;
    private String message;
    private T data;
    private long timestamp = System.currentTimeMillis();

    public static <T> R<T> ok() { return ok(null); }
    public static <T> R<T> ok(T data) {
        R<T> r = new R<>(); r.code = 200; r.message = "success"; r.data = data; return r;
    }
    public static <T> R<T> fail(int code, String message) {
        R<T> r = new R<>(); r.code = code; r.message = message; return r;
    }
}