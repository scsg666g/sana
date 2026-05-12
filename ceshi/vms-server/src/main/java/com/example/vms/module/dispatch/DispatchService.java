package com.example.vms.module.dispatch;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import org.springframework.stereotype.Service;

@Service
public class DispatchService {
    private final DispatchMapper mapper;
    public DispatchService(DispatchMapper mapper) { this.mapper = mapper; }

    public IPage<Dispatch> page(long current, long size) {
        return mapper.selectPage(new Page<>(current, size), new QueryWrapper<Dispatch>().orderByDesc("id"));
    }
    public Dispatch get(Long id) { return mapper.selectById(id); }
    public Long create(Dispatch e) { mapper.insert(e); return e.getId(); }
    public boolean update(Dispatch e) { return mapper.updateById(e) > 0; }
    public boolean delete(Long id) { return mapper.deleteById(id) > 0; }
}